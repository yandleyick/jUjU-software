using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

namespace Frame.App.Playback;

// Bind only the client ABI used by Frame. All filenames and native strings use UTF-8.
internal static class MpvNative
{
    private const string Library = "Frame.Embedded.Mpv";
    private const CallingConvention C = CallingConvention.Cdecl;
    public const int Flag = 3, Integer = 4, DoubleFormat = 5, NodeFormat = 6;

    static MpvNative() => NativeLibrary.SetDllImportResolver(typeof(MpvNative).Assembly, Resolve);

    private static nint Resolve(string name, Assembly assembly, DllImportSearchPath? searchPath)
    {
        if (name != Library) return 0;
        foreach (string file in new[] { "libmpv-2.dll", "mpv-2.dll" })
        {
            string path = Path.Combine(AppContext.BaseDirectory, "native", "mpv", file);
            if (!File.Exists(path)) continue;
            // Dependencies may be resolved only beside libmpv or in System32.
            nint module = LoadLibraryEx(path, 0, 0x100 | 0x800);
            if (module == 0) throw new DllNotFoundException(new Win32Exception(Marshal.GetLastWin32Error()).Message);
            return module;
        }
        throw new DllNotFoundException("The embedded player is missing from native/mpv.");
    }

    [DllImport("kernel32", EntryPoint = "LoadLibraryExW", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern nint LoadLibraryEx(string path, nint file, int flags);

    [StructLayout(LayoutKind.Sequential)]
    public struct Event { public int Id, Error; public ulong UserData; public nint Data; }
    [StructLayout(LayoutKind.Sequential)]
    public struct PropertyEvent { public nint Name; public int Format; public nint Data; }
    [StructLayout(LayoutKind.Sequential)]
    public struct EndEvent { public int Reason, Error; public long EntryId; }
    [StructLayout(LayoutKind.Sequential)]
    private struct NodeList { public int Count; public nint Values, Keys; }

    // x64 mpv_node is an 8-byte union followed by mpv_format and alignment padding.
    [StructLayout(LayoutKind.Sequential)]
    internal struct Node
    {
        public long Value;
        public int Format;

        public Node this[string key]
        {
            get
            {
                if (Format != 8 || Value == 0) return default;
                var list = Marshal.PtrToStructure<NodeList>((nint)Value);
                for (int i = 0; i < list.Count; i++)
                    if (Utf8(Marshal.ReadIntPtr(list.Keys, i * IntPtr.Size)) == key)
                        return Marshal.PtrToStructure<Node>(list.Values + i * Marshal.SizeOf<Node>());
                return default;
            }
        }

        public IEnumerable<Node> Items()
        {
            if (Format != 7 || Value == 0) yield break;
            var list = Marshal.PtrToStructure<NodeList>((nint)Value);
            for (int i = 0; i < list.Count; i++)
                yield return Marshal.PtrToStructure<Node>(list.Values + i * Marshal.SizeOf<Node>());
        }
        public string Text => Format == 1 ? Utf8((nint)Value) : "";
        public bool Yes => Format == Flag && (int)Value != 0;
    }

    public static string Utf8(nint pointer) => pointer == 0 ? "" : Marshal.PtrToStringUTF8(pointer) ?? "";
    public static string Number(double value) => value.ToString("R", CultureInfo.InvariantCulture);
    public static void Check(int status)
    {
        if (status < 0) throw new InvalidOperationException(Utf8(mpv_error_string(status)));
    }

    public static long LoadFile(nint handle, string path, string options)
    {
        var args = new[] { "loadfile", path, "replace", "-1", options };
        var ptrs = new nint[args.Length + 1];
        try
        {
            for (int i = 0; i < args.Length; i++) ptrs[i] = Marshal.StringToCoTaskMemUTF8(args[i]);
            Check(mpv_command_ret(handle, ptrs, out var result));
            try { return result["playlist_entry_id"].Value; }
            finally { mpv_free_node_contents(ref result); }
        }
        finally { foreach (nint pointer in ptrs) Marshal.FreeCoTaskMem(pointer); }
    }

    public static void Set(nint handle, string name, string value) => Check(mpv_set_property_string(handle, name, value));
    public static void Option(nint handle, string name, string value) => Check(mpv_set_option_string(handle, name, value));

    [DllImport(Library, CallingConvention = C)] public static extern nint mpv_create();
    [DllImport(Library, CallingConvention = C)] public static extern int mpv_initialize(nint handle);
    [DllImport(Library, CallingConvention = C)] public static extern void mpv_terminate_destroy(nint handle);
    [DllImport(Library, CallingConvention = C)] private static extern nint mpv_error_string(int error);
    [DllImport(Library, CallingConvention = C)] public static extern nint mpv_wait_event(nint handle, double timeout);
    [DllImport(Library, CallingConvention = C)] private static extern int mpv_command_ret(nint handle, [In] nint[] args, out Node result);
    [DllImport(Library, CallingConvention = C)] public static extern void mpv_free_node_contents(ref Node node);
    [DllImport(Library, CallingConvention = C)] public static extern int mpv_get_property(nint handle, [MarshalAs(UnmanagedType.LPUTF8Str)] string name, int format, out Node result);
    [DllImport(Library, CallingConvention = C)] public static extern int mpv_observe_property(nint handle, ulong tag, [MarshalAs(UnmanagedType.LPUTF8Str)] string name, int format);
    [DllImport(Library, CallingConvention = C)] private static extern int mpv_set_option_string(nint handle, [MarshalAs(UnmanagedType.LPUTF8Str)] string name, [MarshalAs(UnmanagedType.LPUTF8Str)] string value);
    [DllImport(Library, CallingConvention = C)] private static extern int mpv_set_property_string(nint handle, [MarshalAs(UnmanagedType.LPUTF8Str)] string name, [MarshalAs(UnmanagedType.LPUTF8Str)] string value);
}
