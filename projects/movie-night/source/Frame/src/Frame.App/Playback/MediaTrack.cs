using System.Globalization;
using System.Text.RegularExpressions;

namespace Frame.App.Playback;

public sealed record MediaTrack(int Id, string Language, string Title, bool Original, bool Forced,
    bool Commentary, bool Descriptive, bool Default)
{
    public string DisplayName => Id <= 0 ? Title : string.Join(" · ", new[] { $"Track {Id}", Language, Title }.Where(s => s.Length > 0));
    public override string ToString() => DisplayName;
}

internal static class TrackSelection
{
    private static readonly Dictionary<string, string> Languages = BuildLanguageMap();
    private static Dictionary<string, string> BuildLanguageMap()
    {
        var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            ["ger"]="de", ["fre"]="fr", ["dut"]="nl", ["chi"]="zh", ["cze"]="cs", ["slo"]="sk",
            ["rum"]="ro", ["gre"]="el", ["baq"]="eu", ["alb"]="sq", ["arm"]="hy", ["bur"]="my",
            ["ice"]="is", ["mac"]="mk", ["mao"]="mi", ["may"]="ms", ["per"]="fa", ["tib"]="bo",
            ["wel"]="cy", ["geo"]="ka", ["und"]="", ["unknown"]="", ["mul"]="", ["zxx"]=""
        };
        foreach (var culture in CultureInfo.GetCultures(CultureTypes.NeutralCultures))
        {
            if (culture.Name.Length == 0) continue;
            var lang = culture.TwoLetterISOLanguageName;
            map.TryAdd(culture.ThreeLetterISOLanguageName, lang);
            map.TryAdd(culture.EnglishName, lang);
            map.TryAdd(lang, lang);
        }
        return map;
    }

    internal static string Language(string? raw)
    {
        string language = (raw ?? "").Trim().Split('-', '_')[0];
        return Languages.GetValueOrDefault(language, language.ToLowerInvariant());
    }

    internal static bool IsFeatureAudio(MediaTrack t) => !t.Commentary && !t.Descriptive &&
        !Regex.IsMatch(t.Title, @"\b(commentary|descriptive|description|dubbed|dub)\b", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    internal static bool IsFullSubtitle(MediaTrack t) => !t.Forced && !t.Commentary &&
        !Regex.IsMatch(t.Title, @"\b(forced|signs?|songs?|commentary|foreign.parts.only)\b", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    internal static bool IsEnglish(MediaTrack t) => Language(t.Language) == "en";
    private static bool IsOriginal(MediaTrack t) => t.Original ||
        Regex.IsMatch(t.Title, @"^(?:\p{L}+\s*[-(/·:]\s*)?original(?:\s+(?:audio|soundtrack|language))?(?:\s*\)|\s*[-/·:].*)?$",
            RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    internal static MediaTrack? OriginalAudio(IEnumerable<MediaTrack> tracks, string expected) =>
        tracks.Where(IsFeatureAudio).Where(t => expected.Length == 0 ? IsOriginal(t) :
            Language(t.Language) == expected || (Language(t.Language).Length == 0 && IsOriginal(t)))
            .OrderByDescending(IsOriginal).ThenByDescending(t => t.Default).FirstOrDefault();

    internal static MediaTrack? EnglishSubtitles(IEnumerable<MediaTrack> tracks) =>
        tracks.Where(t => IsFullSubtitle(t) && IsEnglish(t)).OrderByDescending(t => t.Default).FirstOrDefault();
}
