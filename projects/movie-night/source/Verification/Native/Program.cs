using System.Buffers.Binary;
using System.Formats.Asn1;
using System.Reflection.PortableExecutable;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Cryptography.Pkcs;
using System.Security.Cryptography.X509Certificates;
using Microsoft.Win32.SafeHandles;

internal static class ReleaseChecks
{
    // Uses the Windows catalog API for the executable digest, the .NET CMS/ASN.1
    // implementations for the signed attributes and the system roots for the TSA.
    // The application certificate is compared to its own supplied SHA-256 pin only.
    [DllImport("wintrust.dll", CharSet=CharSet.Unicode,SetLastError=true)]
    static extern bool CryptCATAdminAcquireContext2(out nint context,nint subsystem,string algorithm,nint policy,uint flags);
    [DllImport("wintrust.dll", SetLastError=true)]
    static extern bool CryptCATAdminCalcHashFromFileHandle2(nint context,SafeFileHandle file,ref uint length,byte[] hash,uint flags);
    [DllImport("wintrust.dll", SetLastError=true)]
    static extern bool CryptCATAdminReleaseContext(nint context,uint flags);
    static void Check(bool ok,string error) { if(!ok) throw new CryptographicException(error); }
    static byte[] Digest(FileStream file)
    {
        if(!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException();
        Check(CryptCATAdminAcquireContext2(out var ctx,0,"SHA256",0,0),"No SHA-256 catalog context.");
        try {
            file.Position=0;
            var digest=new byte[32]; uint n=32;
            Check(CryptCATAdminCalcHashFromFileHandle2(ctx,file.SafeFileHandle,ref n,digest,0)&&n==32,"Windows could not hash executable.");
            return digest;
        } finally {CryptCATAdminReleaseContext(ctx,0);}
    }
    static void VerifyTsa(Rfc3161TimestampToken token,X509Certificate2 cert)
    {
        using var chain=new X509Chain();
        chain.ChainPolicy.ApplicationPolicy.Add(new Oid("1.3.6.1.5.5.7.3.8"));
        chain.ChainPolicy.ExtraStore.AddRange(token.AsSignedCms().Certificates);
        chain.ChainPolicy.VerificationTime=token.TokenInfo.Timestamp.UtcDateTime;
        chain.ChainPolicy.RevocationMode=X509RevocationMode.Online;
        chain.ChainPolicy.RevocationFlag=X509RevocationFlag.ExcludeRoot;
        chain.ChainPolicy.UrlRetrievalTimeout=TimeSpan.FromSeconds(10);
        Check(chain.Build(cert),"TSA chain check failed. "+string.Join(", ",chain.ChainStatus.Select(x=>x.Status.ToString())));
        Check(token.TokenInfo.HashAlgorithmId.Value=="2.16.840.1.101.3.4.2.1","Expected SHA-256 timestamp.");
        Console.WriteLine($"  RFC 3161 verified  {token.TokenInfo.Timestamp:yyyy-MM-dd HH:mm:ss} UTC  {cert.GetNameInfo(X509NameType.SimpleName,false)}");
    }
    static void Inspect(string path,string pin)
    {
        using var file=File.OpenRead(path);
        var digest=Digest(file);
        file.Position=0;
        using var pe=new PEReader(file,PEStreamOptions.LeaveOpen);
        var entry=pe.PEHeaders.PEHeader!.CertificateTableDirectory;
        Check(entry.Size>8 && entry.Size<=4_194_304 && entry.RelativeVirtualAddress>0 && (long)entry.RelativeVirtualAddress+entry.Size==file.Length,"Unexpected certificate table.");
        file.Position=entry.RelativeVirtualAddress;
        var block=new byte[entry.Size];
        file.ReadExactly(block);
        int length=BinaryPrimitives.ReadInt32LittleEndian(block);
        Check(length>=8 && length<=entry.Size && length+8>entry.Size && BinaryPrimitives.ReadUInt32LittleEndian(block.AsSpan(4))==0x00020200,"Invalid WIN_CERTIFICATE.");
        var cms=new SignedCms();
        cms.Decode(block.AsSpan(8,length-8));
        Check(cms.ContentInfo.ContentType.Value=="1.3.6.1.4.1.311.2.1.4"&&cms.SignerInfos.Count==1,"Not a single Authenticode signature.");
        var signer=cms.SignerInfos[0];
        var cert=signer.Certificate??throw new CryptographicException("Missing certificate.");
        Check(string.Equals(cert.GetCertHashString(HashAlgorithmName.SHA256),pin,StringComparison.OrdinalIgnoreCase),"Unexpected certificate.");
        Check(signer.DigestAlgorithm.Value=="2.16.840.1.101.3.4.2.1","Expected SHA-256 signer.");
        cms.CheckSignature(verifySignatureOnly:true);
        var data=new AsnReader(cms.ContentInfo.Content,AsnEncodingRules.DER);
        var spc=data.ReadSequence();
        data.ThrowIfNotEmpty();
        var image=spc.ReadSequence();
        Check(image.ReadObjectIdentifier()=="1.3.6.1.4.1.311.2.1.15","Incorrect signed content.");
        var digestInfo=spc.ReadSequence();
        Check(digestInfo.ReadSequence().ReadObjectIdentifier()=="2.16.840.1.101.3.4.2.1","Incorrect digest algorithm.");
        Check(digest.AsSpan().SequenceEqual(digestInfo.ReadOctetString()),"Windows Authenticode digest mismatch.");
        spc.ThrowIfNotEmpty();digestInfo.ThrowIfNotEmpty();
        var stamp=signer.UnsignedAttributes.Cast<CryptographicAttributeObject>().Single(a=>a.Oid.Value=="1.3.6.1.4.1.311.3.3.1").Values[0].RawData;
        Check(Rfc3161TimestampToken.TryDecode(stamp,out var token,out var n)&&n==stamp.Length,"Invalid timestamp.");
        Check(token!.VerifySignatureForSignerInfo(signer,out var tsa),"Timestamp does not match signature.");
        var time=token.TokenInfo.Timestamp;
        Check(time>=cert.NotBefore&&time<=cert.NotAfter,"Signature outside validity interval.");
        Console.WriteLine($"{Path.GetFileName(path)}  PE digest and pinned CMS signature verified");
        VerifyTsa(token,tsa!);
    }
    static async Task TimeStamp(string path,bool request)
    {
        var input=await File.ReadAllBytesAsync(path);
        var target=path+".tsr";
        byte[] response;
        Rfc3161TimestampToken token;
        int n;
        if(request) {
            if(File.Exists(target))throw new IOException("A timestamp already exists. Verify that response first.");
            var job=Rfc3161TimestampRequest.CreateFromData(input,HashAlgorithmName.SHA256,nonce:RandomNumberGenerator.GetBytes(20),requestSignerCertificates:true);
            using var client=new HttpClient(new HttpClientHandler{AllowAutoRedirect=false,UseCookies=false}){Timeout=TimeSpan.FromSeconds(18),MaxResponseContentBufferSize=131072};
            using var data=new ByteArrayContent(job.Encode());
            data.Headers.ContentType=new("application/timestamp-query");
            using var reply=await client.PostAsync("http://timestamp.digicert.com",data);
            reply.EnsureSuccessStatusCode();
            response=await reply.Content.ReadAsByteArrayAsync();
            token=job.ProcessResponse(response,out n);
            Check(n==response.Length,"Bad timestamp response.");
        } else {
            response=await File.ReadAllBytesAsync(target);
            var outer=new AsnReader(response,AsnEncodingRules.DER);
            var fields=outer.ReadSequence();
            var status=fields.ReadSequence().ReadInteger();
            Check(status==0||status==1,"Timestamp request was not accepted.");
            var data=fields.ReadEncodedValue();
            fields.ThrowIfNotEmpty();outer.ThrowIfNotEmpty();
            Check(Rfc3161TimestampToken.TryDecode(data,out var parsed,out n)&&n==data.Length,"Malformed timestamp.");
            token=parsed!;
        }
        Check(token.VerifySignatureForData(input,out var tsa),"Signature and timestamp do not match.");
        VerifyTsa(token,tsa!);
        if(request) { using var file=File.Open(target,FileMode.CreateNew,FileAccess.Write);file.Write(response); }
    }
    static async Task<int> Main(string[] args)
    {
        try {
            if(args.Length==2 && args[0] is "stamp" or "verify-stamp")await TimeStamp(args[1],args[0]=="stamp");
            else if(args.Length==3 && args[0]=="compare") {
                using var original=File.OpenRead(args[1]);
                using var signed=File.OpenRead(args[2]);
                Check(Digest(original).AsSpan().SequenceEqual(Digest(signed)),"Executable content changed.");
                Console.WriteLine($"{Path.GetFileName(args[1])}  Windows PE digests match before and after signing");
            }
            else if(args.Length>=3 && args[0]=="authenticode")
                foreach(var path in args[2..])Inspect(path,args[1]);
            else throw new ArgumentException("Use stamp|verify-stamp <signature>, compare <original> <signed>, or authenticode <certificate sha256> <files>.");
            return 0;
        } catch(Exception exception) {Console.Error.WriteLine(exception.Message);return 1;}
    }
}
