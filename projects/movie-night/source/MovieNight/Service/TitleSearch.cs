using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using System.Text.RegularExpressions;
using Frame.Core;

namespace MovieNight;

internal static class TitleSearch
{
    private static readonly HttpClient Http = new(new HttpClientHandler { AutomaticDecompression = DecompressionMethods.All })
    { BaseAddress = new Uri("https://v3-cinemeta.strem.io/"), Timeout = TimeSpan.FromSeconds(9) };

    public static async Task<IReadOnlyList<GoogleMovieCard>> FindAsync(string query, CancellationToken ct)
    {
        // Some store pages use a reissue year. Use original theatrical dates when looking up a title.
        var dated = Regex.Match(query.Trim(), @"^(.+?)\s+\(?(\d{4})\)?$");
        string title = dated.Success ? dated.Groups[1].Value : query;
        int year = dated.Success ? int.Parse(dated.Groups[2].Value) : 0;
        if (dated.Success && !query.EndsWith(')'))
        {
            var literal = await FromCatalogAsync(query, 0, true, ct);
            if (literal.Count > 0) return literal;
        }
        var matches = await FromCatalogAsync(title, year, false, ct);
        return matches.Count > 0 ? matches : await GooglePlayCatalog.GetCardsAsync(query, ct);
    }

    private static async Task<IReadOnlyList<GoogleMovieCard>> FromCatalogAsync(string title, int year, bool exact, CancellationToken ct)
    {
        var queryKey = ReleaseRanking.Normalize(title);
        try
        {
            using var results = await Http.GetFromJsonAsync<JsonDocument>("catalog/movie/top/search=" + Uri.EscapeDataString(title) + ".json", ct);
            if (results is not null && results.RootElement.TryGetProperty("metas", out var metas))
            {
                var candidates = metas.EnumerateArray().Select(row => new { Id = Value(row,"id"), Key = ReleaseRanking.Normalize(Value(row,"name")), Year = Value(row,"releaseInfo") })
                    .Where(item => Regex.IsMatch(item.Id, @"^tt\d{6,12}$") && (!exact || item.Key == queryKey) && (year == 0 || year.ToString() == item.Year))
                    .OrderByDescending(item => item.Key == queryKey).DistinctBy(item => item.Id).Take(12);
                var cards = new List<GoogleMovieCard>();
                foreach (var batch in candidates.Chunk(4))
                {
                    var group = await Task.WhenAll(batch.Select(async item =>
                    {
                        try
                        {
                            using var detail = await Http.GetFromJsonAsync<JsonDocument>("meta/movie/" + item.Id + ".json", ct);
                            if (detail == null || !detail.RootElement.TryGetProperty("meta", out var meta) || Value(meta, "id") != item.Id ||
                                !int.TryParse(Value(meta,"releaseInfo"), out var releaseYear) || (year != 0 && year != releaseYear)) return null;
                            return CinemetaCatalog.ParseMovie(meta, releaseYear, item.Id)?.Card;
                        }
                        catch (Exception e) when (!ct.IsCancellationRequested && e is HttpRequestException or JsonException or OperationCanceledException) { return null; }
                    }));
                    cards.AddRange(group.OfType<GoogleMovieCard>().Where(c => c.ReleaseDate <= DateOnly.FromDateTime(DateTime.Now)));
                }
                if (cards.Count > 0) return cards;
            }
        }
        catch (Exception e) when (!ct.IsCancellationRequested && e is HttpRequestException or JsonException or OperationCanceledException) { }
        return [];
    }
    private static string Value(JsonElement element, string field) =>
        element.TryGetProperty(field, out var value) ? value.ToString() : "";
}
