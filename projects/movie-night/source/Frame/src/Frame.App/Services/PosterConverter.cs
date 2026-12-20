using System.Globalization;
using System.Windows.Data;
namespace Frame.App.Services;

public sealed class PosterConverter : IValueConverter
{
    public object? Convert(object value, Type targetType, object parameter, CultureInfo culture)
        => MovieCarousel.CreatePoster(value as string);

    public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture)
        => Binding.DoNothing;
}
