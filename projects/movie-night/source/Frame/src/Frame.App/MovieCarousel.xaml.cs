using System.Collections.ObjectModel;
using System.Globalization;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using Frame.App.Services;
using Frame.Core;

namespace Frame.App;

public partial class MovieCarousel : UserControl
{
    private readonly ObservableCollection<GoogleMovieCard[]> rows = [];
    private List<GoogleMovieCard> cards = [];
    private int columns = 5;
    private bool hasMore, pageRequested, checkScheduled, primaryEnabled;
    private string? keyboardMovie;
    private int revision;

    public static readonly DependencyProperty TileWidthProperty = DependencyProperty.Register(
        nameof(TileWidth), typeof(double), typeof(MovieCarousel), new PropertyMetadata(220d));
    public static readonly DependencyProperty PosterHeightProperty = DependencyProperty.Register(
        nameof(PosterHeight), typeof(double), typeof(MovieCarousel), new PropertyMetadata(324d));

    public double TileWidth => (double)GetValue(TileWidthProperty);
    public double PosterHeight => (double)GetValue(PosterHeightProperty);
    public GoogleMovieCard? Current { get; private set; }
    public event Action<GoogleMovieCard>? SelectionChanged;
    public event Action? PrimaryAction;
    public event Action? LoadMore;

    public MovieCarousel()
    {
        InitializeComponent();
        Wall.ItemsSource = rows;
    }

    private ScrollViewer? Scroller => Wall.Template?.FindName("GalleryScroller", Wall) as ScrollViewer;

    public void SetCards(IReadOnlyList<GoogleMovieCard> items)
    {
        revision++;
        Current = null;
        keyboardMovie = null;
        DetailStrip.Visibility = Visibility.Collapsed;
        PrimaryButton.IsEnabled = false;
        pageRequested = false;
        cards = Sorted(items);
        RebuildRows(0);
        Scroller?.ScrollToTop();
        QueuePageCheck();
    }

    public void AppendCards(IReadOnlyList<GoogleMovieCard> items)
    {
        pageRequested = false;
        var combined = Sorted(cards.Concat(items));
        if (combined.Count == cards.Count) return;
        var anchor = CaptureAnchor();
        var firstChanged = 0;
        while (firstChanged < cards.Count && ReferenceEquals(cards[firstChanged], combined[firstChanged]))
            firstChanged++;
        cards = combined;
        RebuildRows(firstChanged / columns);
        if (anchor is { } previous && firstChanged <= previous.Index)
            RestoreAnchor(previous);
        QueuePageCheck();
    }

    private static List<GoogleMovieCard> Sorted(IEnumerable<GoogleMovieCard> items) =>
        items.DistinctBy(item => item.Movie.Identity, StringComparer.OrdinalIgnoreCase)
            .OrderByDescending(item => item.ReleaseDate ?? new DateOnly(Math.Clamp(item.Movie.Year, 1, 9999), 1, 1)).ToList();

    private void RebuildRows(int firstRow)
    {
        var rowCount = (cards.Count + columns - 1) / columns;
        if (firstRow == 0) rows.Clear();
        for (var i = firstRow; i < rowCount; i++)
        {
            var start = i * columns;
            var group = cards.GetRange(start, Math.Min(columns, cards.Count - start)).ToArray();
            if (i < rows.Count) rows[i] = group;
            else rows.Add(group);
        }
        while (rows.Count > rowCount) rows.RemoveAt(rows.Count - 1);
    }

    private sealed record ScrollAnchor(string Movie, int Index, double Fraction);
    private ScrollAnchor? CaptureAnchor()
    {
        var scroll = Scroller;
        if (scroll is null || rows.Count == 0 || scroll.VerticalOffset <= 0 || scroll.ExtentHeight <= 0) return null;
        var rowHeight = scroll.ExtentHeight / rows.Count;
        var position = scroll.VerticalOffset / rowHeight;
        var row = Math.Clamp((int)position, 0, rows.Count - 1);
        return new ScrollAnchor(rows[row][0].Movie.Identity, row * columns, position - row);
    }

    private void RestoreAnchor(ScrollAnchor anchor)
    {
        var generation = revision;
        Dispatcher.BeginInvoke(DispatcherPriority.Loaded, new Action(() =>
        {
            if (generation != revision || rows.Count == 0 || Scroller is not { } scroll) return;
            int index = cards.FindIndex(item => item.Movie.Identity == anchor.Movie);
            if (index >= 0)
                scroll.ScrollToVerticalOffset((index / columns + anchor.Fraction) * scroll.ExtentHeight / rows.Count);
        }));
    }

    private void Gallery_Loaded(object sender, RoutedEventArgs e)
    {
        SizeTiles();
        QueuePageCheck();
    }

    private void Wall_SizeChanged(object sender, SizeChangedEventArgs e)
    {
        if (e.WidthChanged) SizeTiles();
        QueuePageCheck();
    }

    private void SizeTiles()
    {
        if (Wall.ActualWidth < 40) return;
        // Reserve the scrollbar gutter so its appearance never changes the number of columns.
        var width = Math.Max(40, Wall.ActualWidth - 12);
        var nextColumns = Math.Max(1, (int)Math.Round(width / 260, MidpointRounding.AwayFromZero));
        var tile = Math.Max(24, Math.Floor(width / nextColumns) - 16);
        if (columns == nextColumns && Math.Abs(TileWidth - tile) < 0.1) return;
        var anchor = CaptureAnchor();
        SetValue(TileWidthProperty, tile);
        SetValue(PosterHeightProperty, (tile - 4) * 1.5);
        if (nextColumns != columns)
        {
            columns = nextColumns;
            RebuildRows(0);
        }
        if (anchor is not null) RestoreAnchor(anchor);
    }

    public void SetHasMore(bool value)
    {
        hasMore = value;
        pageRequested = false;
        QueuePageCheck();
    }

    private void Gallery_VisibilityChanged(object sender, DependencyPropertyChangedEventArgs e)
    {
        if (IsVisible) QueuePageCheck();
    }

    private void Wall_ScrollChanged(object sender, ScrollChangedEventArgs e) => QueuePageCheck();

    private void QueuePageCheck()
    {
        if (!hasMore || pageRequested || checkScheduled || !IsVisible) return;
        checkScheduled = true;
        Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(() =>
        {
            checkScheduled = false;
            if (!hasMore || pageRequested || !IsVisible || LoadMore is null || Scroller is not { ViewportHeight: > 0 } scroll) return;
            if (scroll.ScrollableHeight - scroll.VerticalOffset > Math.Min(480, scroll.ViewportHeight * 0.8)) return;
            pageRequested = true;
            LoadMore.Invoke();
        }));
    }

    public void SetPrimaryAction(string label, bool enabled)
    {
        primaryEnabled = enabled;
        PrimaryButton.Content = label;
        PrimaryButton.IsEnabled = enabled && Current is not null;
    }

    private void Movie_Click(object sender, RoutedEventArgs e)
    {
        if (sender is Button { Tag: GoogleMovieCard movie }) OpenDetails(movie);
    }

    private void OpenDetails(GoogleMovieCard item)
    {
        Current = item;
        keyboardMovie = item.Movie.Identity;
        MovieName.Text = item.Movie.Title;
        var year = item.Movie.Year > 0 ? item.Movie.Year.ToString(CultureInfo.CurrentCulture) : "";
        MovieFacts.Text = string.Join("   ·   ", new[] { year, item.Runtime, item.Certificate, item.Rating }.Where(value => !string.IsNullOrWhiteSpace(value)));
        MovieFacts.Visibility = MovieFacts.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        DetailStrip.Visibility = Visibility.Visible;
        PrimaryButton.IsEnabled = primaryEnabled;
        SelectionChanged?.Invoke(item);
        BackButton.Focus();
    }

    private void Back_Click(object sender, RoutedEventArgs e) => CloseDetails();

    private void CloseDetails()
    {
        if (Current is null) return;
        var key = Current.Movie.Identity;
        Current = null;
        DetailStrip.Visibility = Visibility.Collapsed;
        PrimaryButton.IsEnabled = false;
        // The grid remains scrollable while the detail strip is open.
        if (VisibleButton(key) is { } button) button.Focus();
        else FocusVisibleTile();
    }

    private void Primary_Click(object sender, RoutedEventArgs e)
    {
        if (primaryEnabled && Current is not null) PrimaryAction?.Invoke();
    }

    private void Gallery_KeyDown(object sender, KeyEventArgs e)
    {
        if (Keyboard.Modifiers != ModifierKeys.None) return;
        if (e.Key == Key.Escape && Current is not null)
        {
            CloseDetails();
            e.Handled = true;
            return;
        }
        if (e.OriginalSource is not Button { Tag: GoogleMovieCard item }) return;
        keyboardMovie = item.Movie.Identity;
        if (e.Key == Key.Enter)
        {
            if (!e.IsRepeat) OpenDetails(item);
            e.Handled = true;
            return;
        }
        var offset = e.Key switch { Key.Left => -1, Key.Right => 1, Key.Up => -columns, Key.Down => columns, _ => 0 };
        if (offset != 0)
        {
            Move(offset);
            e.Handled = true;
        }
    }

    public bool Move(int offset)
    {
        if (cards.Count == 0 || offset == 0) return false;
        var previous = cards.FindIndex(item => item.Movie.Identity == keyboardMovie);
        int index = previous < 0 ? 0 : (int)Math.Clamp((long)previous + offset, 0, cards.Count - 1);
        if (index == previous) return false;
        var movie = cards[index];
        keyboardMovie = movie.Movie.Identity;
        Wall.ScrollIntoView(rows[index / columns]);
        Wall.UpdateLayout();
        ButtonInRow(index)?.Focus();
        return true;
    }

    private Button? ButtonInRow(int index)
    {
        var container = Wall.ItemContainerGenerator.ContainerFromIndex(index / columns) as ListBoxItem;
        if (container is null) return null;
        return FindTile(container, cards[index].Movie.Identity);
    }

    private static Button? FindTile(DependencyObject node, string identity)
    {
        if (node is Button { Tag: GoogleMovieCard movie } tile && movie.Movie.Identity == identity) return tile;
        for (var i = 0; i < VisualTreeHelper.GetChildrenCount(node); i++)
            if (FindTile(VisualTreeHelper.GetChild(node, i), identity) is { } found) return found;
        return null;
    }

    private Button? VisibleButton(string identity)
    {
        var index = cards.FindIndex(item => item.Movie.Identity == identity);
        if (index < 0 || ButtonInRow(index) is not { } button) return null;
        var top = button.TranslatePoint(new Point(), Wall).Y;
        return top >= -1 && top + button.ActualHeight <= Wall.ActualHeight + 1 ? button : null;
    }

    private void FocusVisibleTile()
    {
        var anchor = CaptureAnchor();
        if (cards.Count == 0) return;
        int index = anchor is null ? 0 : Math.Min(cards.Count - 1, anchor.Index + (anchor.Fraction > 0.02 ? columns : 0));
        keyboardMovie = cards[index].Movie.Identity;
        ButtonInRow(index)?.Focus();
    }
    public static ImageSource? CreatePoster(string? source)
    {
        if (string.IsNullOrWhiteSpace(source)) return null;
        try
        {
            if (source.StartsWith("data:image/", StringComparison.OrdinalIgnoreCase))
            {
                var divider = source.IndexOf(',');
                if (divider < 0 || divider > 35 || source.Length - divider > 4_000_000) return null;
                var header = source[..divider].ToLowerInvariant();
                if (header is not ("data:image/jpeg;base64" or "data:image/jpg;base64" or "data:image/png;base64" or "data:image/webp;base64" or "data:image/gif;base64"))
                    return null;
                using var bytes = new MemoryStream(Convert.FromBase64String(source[(divider + 1)..]), false);
                var bitmap = new BitmapImage();
                bitmap.BeginInit();
                bitmap.CacheOption = BitmapCacheOption.OnLoad;
                bitmap.DecodePixelWidth = 440;
                bitmap.StreamSource = bytes;
                bitmap.EndInit();
                bitmap.Freeze();
                return bitmap;
            }
            if (!Uri.TryCreate(source, UriKind.Absolute, out var uri) || uri.Scheme != Uri.UriSchemeHttps ||
                uri.UserInfo.Length > 0 || BrowserPolicy.IsLocal(uri)) return null;

            var online = new BitmapImage();
            online.BeginInit();
            online.DecodePixelWidth = 440;
            online.UriSource = uri;
            online.EndInit();
            return online;
        }
        catch (Exception error) when (error is ArgumentException or FormatException or IOException or NotSupportedException
                                     or InvalidOperationException or OverflowException or System.Runtime.InteropServices.COMException)
        {
            return null;
        }
    }


}

public sealed class MoviePosterConverter : IValueConverter
{
    private const int Capacity = 54;
    private readonly Dictionary<string, ImageSource?> images = new(StringComparer.Ordinal);
    private readonly Queue<string> order = new();

    public object? Convert(object value, Type targetType, object parameter, CultureInfo culture)
    {
        if (value is not string source || string.IsNullOrWhiteSpace(source)) return null;
        if (images.TryGetValue(source, out var existing)) return existing;
        if (order.Count >= Capacity) images.Remove(order.Dequeue());
        var image = MovieCarousel.CreatePoster(source);
        images[source] = image;
        order.Enqueue(source);
        return image;
    }

    public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) => Binding.DoNothing;
}
