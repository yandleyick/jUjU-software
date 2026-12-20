using System.Globalization;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using HtmlAgilityPack;

namespace Frame.Core;

internal sealed class ReleaseTracks
{
    private const RegexOptions Ignore = RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;
    private const string AudioLabel = @"(?:audio(?:\s*tracks?)?|аудио(?:дорожк[аи])?|звуков(?:ые|ая)\s+дорожк[аи]|звук|языки?\s+(?:аудио|звука))";
    private const string SubLabel = @"(?:subtitles?|subs|text|субтитр[ыа]?)";
    private const string Commentary = @"комментари|commentary|descriptive audio|audio description|тифлокоммент";
    private const string Forced = @"\bforced\b|форсир|вынужден|только\s+надпис|signs\s*(?:and|&)\s*songs|songs\s*(?:and|&)\s*signs";
    private const string Full = @"\b(?:full|sdh|cc|полны[ей]|полная|обычны[ей])\b";
    private const string OriginalTrack = @"\b(?:original(?:\s+(?:audio|track))?|orig|оригинал(?:ьн(?:ая|ый|ое|ые))?)\b";
    private readonly HashSet<string> audio = [];
    internal IEnumerable<string> AudioLanguages => audio;
    internal bool Original { get; private set; }
    internal bool EnglishSubs { get; private set; }
    private bool englishForced;
    internal bool EnglishForcedOnly => englishForced && !EnglishSubs;
    internal int Year { get; private set; }
    internal int Resolution { get; private set; }
    internal ReleaseSource Source { get; private set; }
    internal double Bitrate { get; private set; }
    internal bool Unsupported { get; private set; }
    internal bool NonFilmMedia { get; private set; }

    internal static ReleaseTracks Parse(HtmlNode post)
    {
        var lines = new StringBuilder();
        AppendText(post, lines);
        var result = new ReleaseTracks();
        var section = "";
        var track = new List<string>();
        void Flush()
        {
            if (track.Count == 0) return;
            var mediainfo = track.Any(x => Regex.IsMatch(x, @"^(?:language|язык)\s*:", Ignore));
            var content = mediainfo ? string.Join(" ", track.Where(x => Regex.IsMatch(x,
                @"^(?:language|язык|title|название|forced|принудительн\w*)\s*:", Ignore))) : string.Join(" ", track);
            if (section == "audio") result.ReadAudio(content, mediainfo);
            if (section == "subs") result.ReadSubs(content, mediainfo);
            if (section == "video") result.ReadVideo(string.Join("\n", track));
            track.Clear();
        }
        foreach (var raw in lines.ToString().Split('\n'))
        {
            var line = Regex.Replace(raw, @"\s+", " ").Trim();
            if (line.Length == 0) continue;
            var start = Regex.Match(line, @"^\s*(?<kind>" + AudioLabel + "|" + SubLabel + @"|video(?:\s*track)?|видео(?:дорожка)?)(?:\s*(?:#|№)?\s*\d+)?\s*(?::\s*(?<data>.*)|$)", Ignore);
            if (start.Success)
            {
                Flush();
                var kind = start.Groups["kind"].Value;
                section = Regex.IsMatch(kind, "^" + AudioLabel + "$", Ignore) ? "audio" :
                    Regex.IsMatch(kind, "^" + SubLabel + "$", Ignore) ? "subs" : "video";
                var data = start.Groups["data"].Value;
                if (data.Length > 0) track.Add(data);
                continue;
            }
            if (Regex.IsMatch(line, @"^(?:общая информация|general|menu|формат контейнера|качество|качество видео|формат файла|контейнер|формат|container|file format|quality|год(?: выпуска)?|перевод|описание|название|страна|режиссер|жанр|продолжительность|скриншот\w*|состав раздачи|доп\. информация)\s*(?::|$)", Ignore))
            {
                // MediaInfo also has a Format field inside each numbered track.
                if (section.Length > 0 && Regex.IsMatch(line, @"^формат\s*:", Ignore) &&
                    Regex.IsMatch(line, @"\b(?:AC-?3|DTS|AAC|UTF-?8|ASS|PGS|FLAC|TrueHD|HEVC|AVC)\b", Ignore))
                { track.Add(line); continue; }
                Flush(); section = "";
            }
            result.ReadField(line);
            if (section.Length > 0 && track.Count < 180) track.Add(line);
        }
        Flush();
        return result;
    }

    private void ReadAudio(string text, bool mediainfo)
    {
        foreach (var item in mediainfo ? [text] : Regex.Split(text, @";|\s+\|\s+|\s*/\s*(?=\d+\s*[).])"))
        {
            if (Regex.IsMatch(item, Commentary, Ignore)) continue;
            foreach (var code in MovieLanguages.Find(item)) audio.Add(code);
            if (Regex.IsMatch(item, OriginalTrack, Ignore) && !Regex.IsMatch(item,
                @"\b(?:no|without)\s+(?:the\s+)?original|без\s+оригинал|оригинал\w*\s*(?:[-:]\s*)?(?:нет|отсутств)", Ignore)) Original = true;
        }
    }

    private void ReadSubs(string text, bool mediainfo)
    {
        foreach (var item in mediainfo ? [text] : Regex.Split(text, @"[,;/|](?![^()]*\))"))
        {
            if (!MovieLanguages.Find(item).Contains("en") || Regex.IsMatch(item, Commentary, Ignore)) continue;
            var yes = Regex.IsMatch(item, @"(?:forced|принудительн\w*)\s*:\s*(?:yes|да)\b", Ignore);
            var cleaned = Regex.Replace(item, @"(?:forced|принудительн\w*)\s*:\s*(?:no|нет)\b|\bnon[- ]forced\b", "", Ignore);
            if ((yes || Regex.IsMatch(cleaned, Forced, Ignore)) && !Regex.IsMatch(cleaned, Full, Ignore))
                englishForced = true;
            else if (!Regex.IsMatch(item, @"без\s+англ|(?:no|without)\s+english|английск\w*\s*(?:[-:]\s*)?(?:нет|отсутств)", Ignore))
                EnglishSubs = true;
        }
    }

    private void ReadVideo(string text)
    {
        if (Resolution == 0) Resolution = ReleaseRanking.ResolutionIn(text);
        if (Resolution == 0)
        {
            var width = Regex.Match(text, @"(?:^|\n)(?:width|ширина)\s*:\s*([\d ]+)\s*(?:pixels|пикс)", Ignore);
            var height = Regex.Match(text, @"(?:^|\n)(?:height|высота)\s*:\s*([\d ]+)\s*(?:pixels|пикс)", Ignore);
            if (width.Success && height.Success)
                Resolution = ReleaseRanking.ResolutionIn(width.Groups[1].Value.Replace(" ","") + "x" + height.Groups[1].Value.Replace(" ",""));
        }
        var bitrate = Regex.Match(text, @"(?<![\d.,])(?<amount>\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?)\s*(?<unit>[мmkк])(?:bps|bit/s|b/s|бит/с|б/с)", Ignore);
        if (bitrate.Success && double.TryParse(bitrate.Groups["amount"].Value.Replace(" ","").Replace("\u00a0","").Replace(',','.'),
            NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var amount))
            Bitrate = amount * ("mм".Contains(bitrate.Groups["unit"].Value.ToLowerInvariant()) ? 1_000_000 : 1_000);
    }

    private void ReadField(string line)
    {
        var colon = line.IndexOf(':');
        if (colon <= 0 || colon > 38) return;
        var label = line[..colon].Trim();
        var value = line[(colon + 1)..].Trim();
        if (Regex.IsMatch(label, @"^(?:жанр|genre|тип материала|тип раздачи|тип релиза|release type)$", Ignore) &&
            RuTrackerProvider.NonFilm(value)) NonFilmMedia = true;
        if (Regex.IsMatch(label, @"^(?:перевод|озвучка|translation)$", Ignore) &&
            Regex.IsMatch(value, OriginalTrack, Ignore)) ReadAudio(value, false);
        if (Regex.IsMatch(label, @"^(?:год(?: выпуска)?|year|release year)$", Ignore) &&
            Regex.Match(value, @"\b(?:18[89]\d|19\d\d|20\d\d)\b") is { Success: true } y) Year = int.Parse(y.Value);
        if (Regex.IsMatch(label, @"^(?:качество(?: видео)?|quality|формат(?: файла| контейнера)?|контейнер|container|file format|полное имя|complete name)$", Ignore))
        {
            if (ReleaseRanking.UnsupportedTitle(value) || Regex.IsMatch(value,
                @"\b(?:DVD[ -]?Video|Blu[ -]?ray Disc|MPEG[ -]?TS|disk image|образ диска|архив|RAR|ZIP|7z|VOB|AVI|WMV|M2TS|FLV|WebM)\b|\.(?:m2ts|ts|avi|wmv|mov|flv|webm|exe|msi|bdmv|rar|iso)\s*$", Ignore)) Unsupported = true;
            if (Source == ReleaseSource.Unknown) Source = ReleaseRanking.SourceIn(value);
            if (Resolution == 0) Resolution = ReleaseRanking.ResolutionIn(value);
        }
        if (Regex.IsMatch(label, @"^(?:разрешение|resolution|video bitrate|битрейт видео)$", Ignore)) ReadVideo(value);
    }

    private static void AppendText(HtmlNode node, StringBuilder output)
    {
        if (node.Name is "script" or "style" || node.NodeType == HtmlNodeType.Comment) return;
        if (node.NodeType == HtmlNodeType.Text)
        { output.Append(WebUtility.HtmlDecode(node.InnerText)); return; }
        var block = node.Name is "br" or "div" or "p" or "tr" or "li" or "pre" or "blockquote" or "hr";
        if (block) output.AppendLine();
        foreach (var child in node.ChildNodes) AppendText(child, output);
        if (block) output.AppendLine();
    }
}
