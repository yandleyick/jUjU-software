namespace Frame.Core;

/// <summary>Checks candidates in catalog order. A failed batch stays queued for Retry.</summary>
public sealed class ListedMovieShelf(
    Func<CancellationToken, Task<IReadOnlyList<GoogleMovieCard>>> nextCandidates,
    Func<Movie, CancellationToken, Task<bool>> hasListing)
{
    private readonly Queue<GoogleMovieCard> _pending = new();
    private readonly HashSet<string> _seen = new(StringComparer.OrdinalIgnoreCase);
    public bool Exhausted { get; private set; }

    // The caller serializes reads. A small batch can reach the UI while the rest of a catalog page is checked.
    public async Task<IReadOnlyList<GoogleMovieCard>> NextBatchAsync(CancellationToken ct)
    {
        while (!Exhausted && _pending.Count == 0)
        {
            var candidates = await nextCandidates(ct).ConfigureAwait(false);
            ct.ThrowIfCancellationRequested();
            if (candidates.Count == 0) Exhausted = true;
            foreach (var candidate in candidates)
                if (_seen.Add(candidate.Movie.Identity)) _pending.Enqueue(candidate);
        }
        var batch = _pending.Take(3).ToArray();
        var results = await Task.WhenAll(batch.Select(card => hasListing(card.Movie, ct))).ConfigureAwait(false);
        ct.ThrowIfCancellationRequested();
        var confirmed = new List<GoogleMovieCard>();
        for (var i = 0; i < results.Length; i++)
        {
            var card = _pending.Dequeue();
            if (results[i]) confirmed.Add(card);
        }
        return confirmed;
    }
}

