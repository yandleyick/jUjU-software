using System.IO;
using System.Text.Json;
using Microsoft.Data.Sqlite;
using Frame.Core;
namespace Frame.App.Services;
public sealed class AppSettings
{
    public string DownloadFolder { get; set; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyVideos), "Frame");
    public bool AutoPlay { get; set; } = true;
    public bool FolderConfirmed { get; set; }
    public double Volume { get; set; } = 70;
}
public sealed class AppStore : IAppRepository
{
    private readonly string _connectionString;
    private readonly object _gate = new();
    public AppStore(string path)
    {
        _connectionString = new SqliteConnectionStringBuilder { DataSource = path, Mode = SqliteOpenMode.ReadWriteCreate }.ToString();
        using var db = Open(); using var cmd = db.CreateCommand();
        cmd.CommandText = "PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS records(kind TEXT NOT NULL,id TEXT NOT NULL,json TEXT NOT NULL,PRIMARY KEY(kind,id)); PRAGMA user_version=1;"; cmd.ExecuteNonQuery();
    }
    private SqliteConnection Open() { var db = new SqliteConnection(_connectionString); db.Open(); return db; }
    private void Save<T>(string kind, string id, T value) { lock (_gate) { using var db = Open(); using var cmd = db.CreateCommand(); cmd.CommandText = "INSERT INTO records(kind,id,json) VALUES($kind,$id,$json) ON CONFLICT(kind,id) DO UPDATE SET json=excluded.json"; cmd.Parameters.AddWithValue("$kind", kind); cmd.Parameters.AddWithValue("$id", id); cmd.Parameters.AddWithValue("$json", JsonSerializer.Serialize(value)); cmd.ExecuteNonQuery(); } }
    private List<T> Load<T>(string kind) { lock (_gate) { using var db = Open(); using var cmd = db.CreateCommand(); cmd.CommandText = "SELECT json FROM records WHERE kind=$kind ORDER BY rowid"; cmd.Parameters.AddWithValue("$kind", kind); using var reader = cmd.ExecuteReader(); var items = new List<T>(); while (reader.Read()) { var item = JsonSerializer.Deserialize<T>(reader.GetString(0)); if (item is not null) items.Add(item); } return items; } }
    public IReadOnlyList<DownloadJob> LoadJobs() => Load<DownloadJob>("job");
    public void SaveJob(DownloadJob job) => Save("job", job.Id, job);
    public IReadOnlyList<LibraryItem> LoadLibrary() => Load<LibraryItem>("library");
    public void SaveLibraryItem(LibraryItem item) => Save("library", item.Id, item);
    public LibraryItem ImportVideo(string path, string title, string videoId)
    {
        lock (_gate)
        {
            string movieId = "yt:" + videoId;
            var item = LoadLibrary().FirstOrDefault(x => x.Movie.Id == movieId) ?? new LibraryItem();
            item.MediaPath = path;
            item.Movie = new Movie { Id = movieId, Title = title };
            item.AddedAt = DateTimeOffset.UtcNow;
            SaveLibraryItem(item);
            return item;
        }
    }
    public void RemoveLibraryItem(string id) { lock (_gate) { using var db = Open(); using var cmd = db.CreateCommand(); cmd.CommandText = "DELETE FROM records WHERE kind='library' AND id=$id"; cmd.Parameters.AddWithValue("$id", id); cmd.ExecuteNonQuery(); } }
    public AppSettings LoadSettings() => Load<AppSettings>("settings").FirstOrDefault() ?? new();
    public void SaveSettings(AppSettings settings) => Save("settings", "main", settings);
}
