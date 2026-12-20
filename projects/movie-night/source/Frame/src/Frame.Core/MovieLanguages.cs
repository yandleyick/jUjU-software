using System.Globalization;
using System.Text.RegularExpressions;

namespace Frame.Core;

internal static class MovieLanguages
{
    private static readonly Dictionary<string, string> Names = BuildNames();
    private static readonly Regex Tokens = new(@"[\p{L}]+", RegexOptions.CultureInvariant);
    private static readonly (string Stem, string Code)[] RussianNames =
    [
        ("английск","en"), ("русск","ru"), ("французск","fr"), ("немецк","de"), ("испанск","es"),
        ("итальянск","it"), ("японск","ja"), ("корейск","ko"), ("португальск","pt"),
        ("китайск","zh"), ("кантонск","yue"), ("мандаринск","cmn"), ("польск","pl"),
        ("шведск","sv"), ("норвежск","no"), ("датск","da"), ("датски","da"),
        ("нидерландск","nl"), ("голландск","nl"), ("финск","fi"), ("исландск","is"),
        ("чешск","cs"), ("словацк","sk"), ("украинск","uk"), ("венгерск","hu"),
        ("турецк","tr"), ("арабск","ar"), ("иврит","he"), ("хинди","hi"), ("персидск","fa"),
        ("бразильск","pt"), ("греческ","el"), ("тайск","th"), ("индонезийск","id"),
        ("румынск","ro"), ("литовск","lt"), ("латышск","lv"), ("эстонск","et"),
        ("болгарск","bg"), ("сербск","sr"), ("хорватск","hr"), ("вьетнамск","vi"),
        ("тамильск","ta"), ("телугу","te"), ("бенгальск","bn")
    ];

    private static Dictionary<string, string> BuildNames()
    {
        var names = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var culture in CultureInfo.GetCultures(CultureTypes.NeutralCultures))
        {
            var code = culture.TwoLetterISOLanguageName;
            if (code.Length != 2 || string.IsNullOrEmpty(culture.Name)) continue;
            foreach (var name in new[] { code, culture.ThreeLetterISOLanguageName, culture.EnglishName, culture.NativeName })
                names.TryAdd(name.ToLowerInvariant(), code);
        }
        foreach (var (name, code) in new[] { ("fre","fr"), ("ger","de"), ("dut","nl"), ("chi","zh"),
            ("cze","cs"), ("gre","el"), ("rum","ro"), ("persian","fa"), ("farsi","fa"),
            ("cmn","cmn"), ("mandarin","cmn"), ("yue","yue"), ("cantonese","yue"),
            ("eng","en"), ("англ","en"), ("рус","ru"), ("яп","ja"), ("фр","fr"), ("нем","de") })
            names[name] = code;
        return names;
    }

    internal static string Code(string? value)
    {
        var text = (value ?? "").Trim().ToLowerInvariant();
        if (Names.TryGetValue(text, out var code)) return code;
        if (Regex.IsMatch(text, @"^[a-z]{2,3}[-_]") && Names.TryGetValue(text.Split('-', '_')[0], out code)) return code;
        if (!Tokens.IsMatch(text) || !text.All(char.IsLetter)) return "";
        return RussianNames.FirstOrDefault(x => text.StartsWith(x.Stem, StringComparison.Ordinal)).Code ?? "";
    }

    internal static IEnumerable<string> Find(string value)
    {
        foreach (Match match in Tokens.Matches(value))
        {
            var raw = match.Value;
            // Avoid interpreting ordinary English prepositions such as "in", "to" or "is" as track codes.
            if (raw.Length == 2 && !string.Equals(raw, raw.ToUpperInvariant(), StringComparison.Ordinal)
                && !Regex.IsMatch(value, @"^\s*[a-z]{2}(\s*[,/+|]\s*[a-z]{2})*\s*$", RegexOptions.IgnoreCase))
                continue;
            var code = Code(raw);
            if (code.Length > 0) yield return code;
        }
    }
}
