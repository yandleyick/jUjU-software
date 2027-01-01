# Local room relay

The relay handles friend requests, device links, room invitations and playback updates for [FRAME](../Frame/README.md) and [movie night](../MovieNight/README.md). Each player opens a local copy of the movie. The host sends its position and play state, and the guest’s [playback clock](../Shared/Watch/WatchClock.cs) decides when to pause or seek.

## Run the local tests

Run from this directory with Node.js 26.

```sh
node tests/relay.mjs
node tests/local.mjs serve 47813
```

The [first command](tests/relay.mjs) checks **72 API responses** against an in-memory SQLite database. It covers room access, playback order, device pairing, mocked Discord responses and cleanup. The [second command](tests/local.mjs) starts a fresh local server. Keep that terminal open.

Open a second terminal in this same `Relay` directory. With the .NET 10 SDK installed, run the [watch client tests](../Tests/Watch/Program.cs).

```sh
dotnet run --project ../Tests/Watch/Watch.csproj
```

The client tests select `http://127.0.0.1:47813/` automatically. They check that a guest with the wrong cut stays paused and that a renamed copy of the host’s file joins at the right point. Stop the relay with Ctrl+C to discard its test state.

## Connect a development player

Set `FRAME_TEST_RELAY` to `http://127.0.0.1:47813/` in the process that launches the player. Use the exact loopback address. [WatchStorage.cs](../Shared/Watch/WatchStorage.cs) selects a separate test profile for this port. An unrecognized override leaves the hosted relay selected. Use fresh profiles and fictional names.

## Service integration

[worker/relay.ts](worker/relay.ts) exports `relay(request, db, wait)`. The production adapter passes a D1 database and a function that forwards cleanup work to the request context. The [test adapter](tests/local.mjs) shows the database interface and request handling. The [migration](drizzle/0000_powerful_marvel_zombies.sql) defines the tables and indexes.

A deployment supplies its own HTTPS origin and routes requests for `/api/v1/` and `/discord/callback` to the relay. The desktop clients use the origin in [WatchStorage.cs](../Shared/Watch/WatchStorage.cs). The local test adapter is only intended for loopback use.

Discord is optional. The example application ID and callback in this copy are placeholders. The tests mock OAuth and do not send a sign-in request. To connect another deployment, use its own Discord application and registered callback, update the public client settings in the Worker and supply a `/connected` page that displays the returned one-time code from the URL fragment. Never store credentials, live profiles, active invitation links or database exports in Git.
