using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;

namespace ClaudeBot
{
    /// <summary>
    /// What the residents notice walking about (19.10 «Инженер 4»: «поиском и запоминанием того, что на
    /// поверхности есть известняк, могут заниматься как шахтёр, так и сами нпс, когда гуляют… если обнаружена каменная
    /// порода… или камушки известняка, можно запомнить это место»): lime rock — limestone, chalk, marble — bare within 10
    /// blocks of their way (the ground, a cliff, the walls of the miner's gallery) and its loose stones on the ground. One
    /// memory for all the bots, kept in the savegame ("claudebot-sights") and written to claudebots/sights.json, where
    /// limework.py reads it (the lime for the tanner's barrels is ground of these stones).
    /// </summary>
    public class Sightings : ModSystem
    {
        internal class Row
        {
            internal string What, Kind, By;
            internal int X, Y, Z, N;
            internal double T;

            internal JObject ToJson() => new JObject
            {
                ["what"] = What, ["kind"] = Kind, ["pos"] = new JArray(X, Y, Z), ["n"] = N, ["by"] = By, ["t"] = Math.Round(T)
            };
        }

        const int Keep = 400;           // places kept, the newest
        const int Apart = 8;            // a sighting nearer than this to one of its kind is the same place
        ICoreServerAPI sapi;
        readonly List<Row> rows = new List<Row>();
        string path;
        bool dirty, loaded;

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            path = Path.Combine(GamePaths.DataPath, "claudebots", "sights.json");
            api.Event.SaveGameLoaded += Load;
            api.Event.GameWorldSave += () => sapi.WorldManager.SaveGame.StoreData("claudebot-sights", Encoding.UTF8.GetBytes(Json().ToString(Formatting.None)));
            api.Event.RegisterGameTickListener(TickWatch.Watched("sights", Glance), 4000);
            api.Event.RegisterGameTickListener(dt => { if (dirty) Write(); }, 5000);
        }

        void Load()
        {
            try
            {
                byte[] data = sapi.WorldManager.SaveGame.GetData("claudebot-sights");
                if (data != null && JObject.Parse(Encoding.UTF8.GetString(data))["rows"] is JArray arr)
                    foreach (JToken t in arr)
                    {
                        if (!(t is JObject o) || !(o["pos"] is JArray p) || p.Count < 3) continue;
                        rows.Add(new Row
                        {
                            What = (string)o["what"], Kind = (string)o["kind"], By = (string)o["by"], N = (int?)o["n"] ?? 1,
                            T = (double?)o["t"] ?? 0, X = (int)p[0], Y = (int)p[1], Z = (int)p[2]
                        });
                    }
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot read the sightings: " + e.Message);
            }
            loaded = true;
            Write();
        }

        JObject Json()
        {
            var arr = new JArray();
            foreach (Row r in rows) arr.Add(r.ToJson());
            return new JObject { ["rows"] = arr };
        }

        void Write()
        {
            dirty = false;
            try
            {
                JObject m = Json();
                m["ts"] = Math.Round(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0, 2);
                string tmp = path + ".tmp";
                File.WriteAllText(tmp, m.ToString(Formatting.None));
                File.Move(tmp, path, true);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot write sights.json: " + e.Message);
            }
        }

        /// <summary>Every 4 s: each bot that has moved looks round (ClaudeBotSystem.SightTick).</summary>
        void Glance(float dt)
        {
            if (!loaded) return;
            BotManager mgr = sapi.ModLoader.GetModSystem<BotManager>();
            if (mgr == null) return;
            foreach (ClaudeBotSystem b in mgr.Bots)
            {
                try { b.SightTick(this); }
                catch (Exception e) { sapi.Logger.Warning("[ClaudeBot] sightings: " + e.Message); }
            }
        }

        /// <summary>Lime rock (kind "rock") or its loose stones ("stones") seen at p: the place of its kind within Apart
        /// blocks, else a new one; true when it is new.</summary>
        internal bool Notice(string what, string kind, BlockPos p, string by, double now)
        {
            foreach (Row r in rows)
            {
                if (r.What != what || r.Kind != kind) continue;
                if (Math.Abs(r.X - p.X) <= Apart && Math.Abs(r.Z - p.Z) <= Apart && Math.Abs(r.Y - p.Y) <= Apart)
                {
                    if (now - r.T > 600) { r.T = now; r.By = by; dirty = true; }
                    if (r.N < 999) { r.N++; dirty = true; }
                    return false;
                }
            }
            rows.Add(new Row { What = what, Kind = kind, By = by, X = p.X, Y = p.Y, Z = p.Z, N = 1, T = now });
            if (rows.Count > Keep)
            {
                rows.Sort((a, b) => a.T.CompareTo(b.T));
                rows.RemoveRange(0, rows.Count - Keep);
            }
            dirty = true;
            return true;
        }
    }

    public partial class ClaudeBotSystem
    {
        Vec3d sightAt;              // where the bot last looked round for lime rock

        internal static bool LimeRock(string rock) => rock == "limestone" || rock == "chalk" || (rock != null && rock.EndsWith("marble"));

        /// <summary>
        /// Looks round within 10 blocks once it has moved 6 since the last look: bare lime rock (a face of it open to the
        /// air the bot is in or the sky) and loose lime stones on the ground — remembered for all (Sightings).
        /// </summary>
        internal void SightTick(Sightings mem)
        {
            if (bot == null || !bot.Alive) return;
            Vec3d at = bot.ServerPos.XYZ;
            if (sightAt != null && sightAt.SquareDistanceTo(at) < 36) return;
            sightAt = at.Clone();
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int bx = (int)Math.Floor(at.X), by = (int)Math.Floor(at.Y), bz = (int)Math.Floor(at.Z);
            const int R = 10;
            double now = Now();
            var p = new BlockPos(0, 0, 0, 0);
            var seen = new HashSet<string>();
            for (int x = bx - R; x <= bx + R; x++)
                for (int z = bz - R; z <= bz + R; z++)
                {
                    if ((x - bx) * (x - bx) + (z - bz) * (z - bz) > R * R) continue;
                    for (int y = by - 4; y <= by + 5; y++)
                    {
                        p.Set(x, y, z);
                        Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                        if (b == null || b.Code == null || b.Id == 0) continue;
                        string path = b.Code.Path;
                        string kind = path.StartsWith("loosestones-") ? "stones" : path.StartsWith("rock-") ? "rock" : null;
                        if (kind == null) continue;
                        string rock = b.FirstCodePart(1);
                        if (!LimeRock(rock) || (kind == "rock" && !OpenFace(ba, p))) continue;
                        // One place a look and a kind: the nearest cell of it does for its position.
                        if (!seen.Add(rock + kind + (x >> 3) + "," + (z >> 3))) continue;
                        if (mem.Notice(rock, kind, p, botName, now))
                            sapi.Logger.Notification("[ClaudeBot] " + botName + ": noticed " + (kind == "stones" ? "loose " + rock + " stones" : "bare " + rock + " rock")
                                + " at " + p.X + " " + p.Y + " " + p.Z);
                    }
                }
        }

        /// <summary>A face of the block open to the air (not a full solid neighbour): something a walker sees.</summary>
        static bool OpenFace(IBlockAccessor ba, BlockPos p)
        {
            foreach (BlockFacing f in BlockFacing.ALLFACES)
            {
                BlockPos n = p.AddCopy(f);
                Block nb = ba.GetBlock(n, BlockLayersAccess.Solid);
                if (nb == null || nb.Id == 0) return true;
                if (nb.Replaceable >= 6000 && ba.GetBlock(n, BlockLayersAccess.Fluid).Id == 0) return true;
            }
            return false;
        }
    }
}
