using System.Globalization;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;

namespace Frame.Core;

public static class ReleaseRanking
{
    private const RegexOptions Ignore = RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;
    private const string QualityToken = @"\b(?:2160[pi]|1080[pi]|720[pi]|576[pi]|480[pi]|4K|8K|UHD|Blu[ .-]?Ray|BD[ -]?(?:Remux|Rip)|BRRip|HDTV|DVD[ -]?Rip|WEB[ .-]?(?:DL|Rip)|REMUX|HEVC|[xh][ .]?26[45])\b";

    public static IReadOnlyList<ReleaseCandidate> Rank(Movie movie, IEnumerable<ReleaseCandidate> releases)
    {
        var matches = releases.Where(r => r.Seeders > 0 && !r.IsUnsupported && !UnsupportedTitle(r.Title, movie) && IdentityMatches(movie, r)).ToList();
        var knownIds = matches.Select(x => x.ImdbId).Where(x => !string.IsNullOrWhiteSpace(x))
            .Distinct(StringComparer.OrdinalIgnoreCase).Count();
        if (string.IsNullOrWhiteSpace(movie.ImdbId) && knownIds > 1) return [];
        return matches.Where(r => r.Resolution is > 0 and <= 2160 && AudioMatches(movie, r)).OrderByDescending(x => x.Resolution)
            .ThenByDescending(x => x.Source).ThenByDescending(x => x.VideoBitrate)
            .ThenByDescending(x => x.Seeders).ThenBy(x => x.Id, StringComparer.Ordinal).ToList();
    }

    private static bool AudioMatches(Movie movie, ReleaseCandidate release)
    {
        var language = MovieLanguages.Code(movie.OriginalLanguage);
        var languageTrack = language.Length > 0 && release.AudioLanguages.Any(x => MovieLanguages.Code(x) == language);
        return (release.HasOriginalAudio || languageTrack) &&
            (language == "en" || (release.HasEnglishSubtitles && !release.ForcedSubtitlesOnly));
    }

    internal static bool IdentityMatches(Movie movie, ReleaseCandidate release)
    {
        if (movie.Year > 0 && release.Year > 0 && movie.Year != release.Year) return false;
        if (!string.IsNullOrWhiteSpace(movie.ImdbId) && !string.IsNullOrWhiteSpace(release.ImdbId))
            return string.Equals(movie.ImdbId, release.ImdbId, StringComparison.OrdinalIgnoreCase);
        return movie.Year > 0 && movie.Year == release.Year && TitleMatches(movie, release.Title);
    }

    internal static bool TitleMatches(Movie movie, string title)
    {
        var aliases = movie.AlternativeTitles.Append(movie.Title).Select(Normalize)
            .Where(x => x.Length > 0).ToHashSet(StringComparer.Ordinal);
        var firstBracket = title.IndexOf('[');
        var heading = firstBracket < 0 ? title : title[..firstBracket];
        var end = Regex.Match(heading, @"(?:\s|[.(])" + movie.Year + @"(?=\s|[.)]|$)|" + QualityToken, Ignore);
        var values = new List<string> { heading };
        if (end.Success) heading = heading[..end.Index];
        // Typical headings put the bilingual director credit in parentheses after both film titles.
        values.Add(heading);
        var names = Regex.Replace(heading, @"\s*\((?:[^()]*\s/\s[^()]*|(?:реж\.|режисс[её]р|dir\.|director)\s+[^()]*)\)\s*$", "", Ignore);
        values.Add(names);
        values.AddRange(Regex.Split(names, @"\s+/\s+|\s*\|\s*|(?<=[\p{IsCyrillic}])/(?=[A-Za-z])|(?<=[A-Za-z])/(?=\p{IsCyrillic})"));
        return values.Any(x => aliases.Contains(Normalize(x)));
    }

    internal static string Normalize(string input)
    {
        var decomposed = WebUtility.HtmlDecode(input).Normalize(NormalizationForm.FormD).ToLowerInvariant();
        var withoutMarks = Regex.Replace(decomposed, @"\p{M}+", "");
        return Regex.Replace(withoutMarks, @"[^\p{L}\p{N}]+", " ").Trim();
    }

    internal static int YearIn(string title)
    {
        const string year = @"(?<year>18[89]\d|19\d\d|20\d\d)";
        var match = Regex.Match(title, @"[\[(]\s*" + year + @"(?=[\s,)\]/])");
        if (!match.Success)
            match = Regex.Match(title, @"(?<=[\s.])" + year + @"(?=\s*(?:[.\[|(]|$)|\s+" + QualityToken + ")", Ignore);
        return match.Success ? int.Parse(match.Groups["year"].Value, CultureInfo.InvariantCulture) : 0;
    }

    internal static int ResolutionIn(string text)
    {
        var match = Regex.Match(text, @"\b(4320|2160|1440|1080|720|576|540|480|360)[pi]\b", Ignore);
        if (match.Success) return int.Parse(match.Groups[1].Value, CultureInfo.InvariantCulture);
        match = Regex.Match(text, @"\b(7680|4096|3840|2560|2048|1920|1440|1280|720|704|640)\s*[xх×*]\s*(\d{3,4})\b", Ignore);
        if (match.Success)
        {
            var width = int.Parse(match.Groups[1].Value, CultureInfo.InvariantCulture);
            var height = int.Parse(match.Groups[2].Value, CultureInfo.InvariantCulture);
            return width switch { >= 7680 => 4320, >= 3840 => 2160, >= 2560 => 1440, >= 1920 => 1080,
                >= 1280 => 720, _ => height };
        }
        if (Regex.IsMatch(text, @"\b8K\b", Ignore)) return 4320;
        return Regex.IsMatch(text, @"\b(?:UHD|4K)\b", Ignore) ? 2160 : 0;
    }

    internal static ReleaseSource SourceIn(string title)
    {
        if (Regex.IsMatch(title, @"remux", Ignore)) return ReleaseSource.Remux;
        if (Regex.IsMatch(title, @"\b(?:blu[ .-]?ray|bd[ -]?rip|br[ -]?rip)\b", Ignore)) return ReleaseSource.BluRay;
        if (Regex.IsMatch(title, @"\bweb[ .-]?dl\b", Ignore)) return ReleaseSource.WebDl;
        return Regex.IsMatch(title, @"\bweb[ .-]?rip\b", Ignore) ? ReleaseSource.WebRip : ReleaseSource.Unknown;
    }

    internal static bool UnsupportedTitle(string title, Movie? movie = null)
    {
        // A format word can be a genuine title. Preserve subsequent release metadata in this check.
        if (movie is not null)
        {
            foreach (var alias in movie.AlternativeTitles.Append(movie.Title).Where(x => x.Length > 0))
                title = Regex.Replace(title, @"(^|\s/\s)" + Regex.Escape(alias) + @"(?=\s*(?:/|\[|\(|$))", "$1", Ignore);
        }
        return Regex.IsMatch(title,
        @"\b(?:HD[ .-]?(?:CAM|TS)|CAM[ .-]?Rip|CAM|tele[ .-]?(?:sync|cine)|TS|TC|DVD[ .-]?SCR|HD[ .-]?SCR|screener|upscal\w*|апскейл\w*|BDMV|ISO|DVD[59]|BD[ -]?(?:25|50|66|100)|VIDEO_TS|антологи\w*|дилоги\w*|трилоги\w*|тетралоги\w*|киносборник\w*|сборник\s+фильмов|коллекция\s+фильмов|duology|trilogy|quadrilogy|anthology|box[ -]?set|(?:film|movie)[ .-]?(?:pack|collection)|season\s*\d+|сезон\s*[:\d]|S\d{1,2}E\d{1,3})\b|(?:\.|\[|\()\s*(?:rar|zip|7z|iso|exe|msi)\b|\b(?:19|20)\d\d\s*[–—-]\s*(?:19|20)\d\d\b", Ignore);
    }
}
