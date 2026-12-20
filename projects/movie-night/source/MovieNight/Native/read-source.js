if (location.origin !== 'https://rutracker.org') return { signIn: true };
const controller = new AbortController();
const timeout = setTimeout(() => controller.abort(), 26000);
try {
    const reply = await fetch(address, {credentials:'same-origin', redirect:'follow', signal:controller.signal});
    const final = new URL(reply.url);
    if (final.origin !== location.origin) return {error:'Unsupported source response.'};
    if (final.pathname === '/forum/login.php' || reply.status === 401) return {signIn:true};
    if (reply.status === 429) {
        const wait = reply.headers.get('Retry-After') || '60';
        const seconds = /^[0-9]+$/.test(wait) ? Number(wait) : (Date.parse(wait)-Date.now())/1000;
        return {retry:Math.max(1,Number.isFinite(seconds)?seconds:60), error:'RuTracker is busy. Try again shortly.'};
    }
    if (!reply.ok || final.pathname !== new URL(address).pathname) return {error:'RuTracker could not complete this request.'};
    const cap = asBytes ? 8000000 : 5500000;
    if (Number(reply.headers.get('Content-Length')) > cap) return {error:'This source response is too large.'};
    const reader = reply.body.getReader();
    const chunks = [];
    let size = 0;
    while (true) {
        const {done,value} = await reader.read();
        if (done) break;
        size += value.length;
        if (size > cap) { await reader.cancel(); return {error:'This source response is too large.'}; }
        chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk,offset); offset += chunk.length; }
    if (asBytes && bytes[0] === 100 && bytes[bytes.length-1] === 101) {
        const pieces=[];
        for(let i=0;i<size;i+=8192) pieces.push(String.fromCharCode(...bytes.subarray(i,i+8192)));
        return {data:btoa(pieces.join(''))};
    }
    const prefix = new TextDecoder('windows-1252').decode(bytes.subarray(0,1600));
    const label = (reply.headers.get('Content-Type') + ' ' + prefix).match(/charset\s*=\s*["']?([\w-]+)/i)?.[1];
    const text = new TextDecoder(label || 'windows-1251').decode(bytes);
    if (/<input\b[^>]*\bname=["']login_password["']/i.test(text)) return {signIn:true};
    return asBytes ? {error:'This release did not return a torrent.'} : {data:text};
} finally { clearTimeout(timeout); }
