# Local room relay

This is the room service used by the desktop players, with example Discord settings for local development. The SQL migration creates an empty database. The tests use SQLite in memory and simulate Discord’s responses.

Run from this directory with Node.js 26.

```sh
node tests/relay.mjs
node tests/local.mjs serve 47813
```

The second command binds to `127.0.0.1`. Stop it with Ctrl+C to discard all test state. From another terminal, run `dotnet run --project Tests/Watch/Watch.csproj` in the [source root](../). It selects this local server automatically. To use a development client, set `FRAME_TEST_RELAY` to `http://127.0.0.1:47813/` in the launching process. The client uses separate test storage. Use fresh profiles and fictional names.

## Service integration

[worker/relay.ts](worker/relay.ts) exports `relay(request, db, wait)`. The production adapter passes a D1 database and a function that forwards cleanup work to the request context. The [test adapter](tests/local.mjs) shows the database interface and request handling. The [migration](drizzle/0000_powerful_marvel_zombies.sql) defines the tables and indexes.

A deployment supplies its own HTTPS origin and routes requests for `/api/v1/` and `/discord/callback` to the relay. The desktop clients use the origin in [WatchStorage.cs](../Shared/Watch/WatchStorage.cs). The local test adapter is only intended for loopback use.

Discord is optional. The example application ID and callback in this copy are placeholders. The tests mock OAuth and do not send a sign-in request. To connect another deployment, use its own Discord application and registered callback, update the public client settings in the Worker and supply a `/connected` page that displays the returned one-time code from the URL fragment. Never store credentials, live profiles, active invitation links or database exports in Git.
