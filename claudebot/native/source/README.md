# native/claudebot-world.dll — source

`claudebot-world.dll` is the part of «житель как игрок» (the world reacts to residents as to players: AsPlayer.cs)
that needs VintagestoryLib and Harmony, which the game's own compiler does not give a mod's `src/`. So it is built
outside the game and shipped ready in `native/`, which the game's loader leaves alone.

Its whole source is `source/WorldAsPlayer.cs.txt` (the .txt keeps the game's mod loader from scanning it; rename it to
`.cs` to build). To rebuild it (after a game update): compile it as a .NET class library
against the game's `VintagestoryLib.dll`, `VintagestoryAPI.dll` and `Lib/0Harmony.dll` (from the game's folder) and put
the result here as `claudebot-world.dll`.
