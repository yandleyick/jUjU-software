using System.IO;
using System.Windows;
namespace Frame.App;
public partial class App : System.Windows.Application
{
    private Mutex? _instance;
    public static string DataRoot { get; private set; } = "";
    public static string[] Arguments { get; private set; } = [];
    internal static void ConfigureProfile(string[] args)
    {
        Arguments = args;
        var profileIndex = Array.IndexOf(args, "--profile");
        DataRoot = profileIndex >= 0 && profileIndex + 1 < args.Length ? Path.GetFullPath(args[profileIndex + 1]) : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Frame");
        Directory.CreateDirectory(DataRoot);
    }
    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        ConfigureProfile(e.Args);
        var name = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(DataRoot.ToLowerInvariant())))[..20];
        _instance = new Mutex(true, "Local\\Frame_" + name, out var created);
        if (!created) { System.Windows.MessageBox.Show("Frame is already running. Open it from the system tray.", "Frame"); Shutdown(); return; }
        DispatcherUnhandledException += (_, args) => { Log(args.Exception); args.Handled = true; if (MainWindow is MainWindow window) window.ShowStatus("Something interrupted that action. Please try again."); };
        TaskScheduler.UnobservedTaskException += (_, args) => { Log(args.Exception); args.SetObserved(); };
        var main = new MainWindow(); MainWindow = main; main.Show();
    }
    public static void Log(Exception exception)
    {
        try { var path = Path.Combine(DataRoot, "diagnostics.log"); if (File.Exists(path) && new FileInfo(path).Length > 1_000_000) File.WriteAllText(path, ""); File.AppendAllText(path, $"{DateTimeOffset.Now:O} {exception.GetType().Name} at {exception.TargetSite?.DeclaringType?.FullName}.{exception.TargetSite?.Name}{Environment.NewLine}"); } catch { }
    }
    protected override void OnExit(ExitEventArgs e) { _instance?.Dispose(); base.OnExit(e); }
}
