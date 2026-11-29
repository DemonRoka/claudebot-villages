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
    /// What the bots know of ore in the ground: the places where bits of ore lay on the surface (looseores-*). The game
    /// lays such a bit only straight over a block of a vein, and only while the vein is less than about 10 blocks under
    /// the ground (DiscDepositGenerator: the chance of the surface block falls to 0 at depth 1.11 · 9), so a find is
    /// where to dig for that ore later. One memory for all the bots (a village knows what any of its people saw), kept
    /// in the savegame ("claudebot-finds") and written to claudebots/finds.json for the admin panel and the agents.
    /// </summary>
    public class OreFinds : ModSystem
    {
        internal class Find
        {
            internal int Id;
            internal string Ore, Rock, By, State = "seen", Note, DugBy;
            internal readonly List<int[]> Spots = new List<int[]>();     // x, y (the bit), z, and 1 while a bit still lies there
            internal double T, Day, DugT;
            internal int VeinY = int.MinValue, Got;
            internal int[] Shaft;                   // the shaft dug for it: x, z of the bit's column, ground y, turn x, turn z, steps

            internal int Lying
            {
                get
                {
                    int n = 0;
                    foreach (int[] s in Spots) n += s[3];
                    return n;
                }
            }

            /// <summary>The spot nearest to a place (the column to dig under).</summary>
            internal int[] NearestSpot(Vec3d from)
            {
                int[] best = Spots[0];
                double bd = double.MaxValue;
                foreach (int[] s in Spots)
                {
                    double d = (s[0] + 0.5 - from.X) * (s[0] + 0.5 - from.X) + (s[2] + 0.5 - from.Z) * (s[2] + 0.5 - from.Z);
                    if (d < bd) { bd = d; best = s; }
                }
                return best;
            }

            internal double DistanceTo(Vec3d from)
            {
                int[] s = NearestSpot(from);
                return Math.Sqrt((s[0] + 0.5 - from.X) * (s[0] + 0.5 - from.X) + (s[2] + 0.5 - from.Z) * (s[2] + 0.5 - from.Z));
            }

            internal JObject ToJson()
            {
                var spots = new JArray();
                foreach (int[] s in Spots) spots.Add(new JArray(s[0], s[1], s[2], s[3]));
                var o = new JObject
                {
                    ["id"] = Id, ["ore"] = Ore, ["metal"] = ClaudeBotSystem.MetalOfOre(Ore), ["rock"] = Rock, ["spots"] = spots,
                    ["lying"] = Lying, ["by"] = By, ["t"] = Math.Round(T), ["day"] = Math.Round(Day, 2), ["state"] = State
                };
                if (VeinY != int.MinValue) o["veinY"] = VeinY;
                if (Shaft != null) o["shaft"] = new JArray(Shaft[0], Shaft[1], Shaft[2], Shaft[3], Shaft[4], Shaft[5]);
                if (DugBy != null) { o["dugBy"] = DugBy; o["dugT"] = Math.Round(DugT); o["got"] = Got; }
                if (Note != null) o["note"] = Note;
                return o;
            }

            internal static Find FromJson(JObject o)
            {
                var f = new Find
                {
                    Id = (int?)o["id"] ?? 0, Ore = (string)o["ore"], Rock = (string)o["rock"], By = (string)o["by"],
                    State = (string)o["state"] ?? "seen", Note = (string)o["note"], DugBy = (string)o["dugBy"],
                    T = (double?)o["t"] ?? 0, Day = (double?)o["day"] ?? 0, DugT = (double?)o["dugT"] ?? 0,
                    VeinY = (int?)o["veinY"] ?? int.MinValue, Got = (int?)o["got"] ?? 0
                };
                if (o["shaft"] is JArray sh && sh.Count >= 6) f.Shaft = new[] { (int)sh[0], (int)sh[1], (int)sh[2], (int)sh[3], (int)sh[4], (int)sh[5] };
                if (o["spots"] is JArray arr)
                {
                    for (int i = 0; i < arr.Count; i++)
                    {
                        var s = arr[i] as JArray;
                        if (s != null && s.Count >= 3) f.Spots.Add(new[] { (int)s[0], (int)s[1], (int)s[2], s.Count > 3 ? (int)s[3] : 1 });
                    }
                }
                return f;
            }
        }

        ICoreServerAPI sapi;
        readonly List<Find> finds = new List<Find>();
        int nextId = 1;
        bool dirty;
        string path;
        internal bool Loaded;

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            path = Path.Combine(GamePaths.DataPath, "claudebots", "finds.json");
            api.Event.SaveGameLoaded += Load;
            api.Event.GameWorldSave += () => sapi.WorldManager.SaveGame.StoreData("claudebot-finds", Encoding.UTF8.GetBytes(Json().ToString(Formatting.None)));
            api.Event.RegisterGameTickListener(dt => { if (dirty) Write(); }, 2000);
        }

        internal static OreFinds Of(ICoreServerAPI api) => api.ModLoader.GetModSystem<OreFinds>();

        void Load()
        {
            try
            {
                byte[] data = sapi.WorldManager.SaveGame.GetData("claudebot-finds");
                if (data != null)
                {
                    JObject m = JObject.Parse(Encoding.UTF8.GetString(data));
                    nextId = (int?)m["next"] ?? 1;
                    if (m["finds"] is JArray arr)
                    {
                        for (int i = 0; i < arr.Count; i++)
                        {
                            if (!(arr[i] is JObject o)) continue;
                            Find f = Find.FromJson(o);
                            if (f.Ore == null || f.Spots.Count == 0) continue;
                            finds.Add(f);
                            if (f.Id >= nextId) nextId = f.Id + 1;
                        }
                    }
                }
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot read the ore finds: " + e.Message);
            }
            Loaded = true;
            Write();
        }

        JObject Json()
        {
            var arr = new JArray();
            foreach (Find f in finds) arr.Add(f.ToJson());
            return new JObject { ["next"] = nextId, ["finds"] = arr };
        }

        /// <summary>claudebots/finds.json: the finds for the panel, the board and the agents.</summary>
        void Write()
        {
            dirty = false;
            try
            {
                JObject m = Json();
                m["ts"] = Math.Round(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0, 2);
                string tmp = path + ".tmp";
                File.WriteAllText(tmp, m.ToString(Formatting.Indented));
                File.Move(tmp, path, true);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot write finds.json: " + e.Message);
            }
        }

        internal Find[] All => finds.ToArray();

        internal Find Get(int id)
        {
            foreach (Find f in finds) if (f.Id == id) return f;
            return null;
        }

        /// <summary>
        /// A bit of ore seen at p: a spot of the find of that ore within 10 blocks (one deposit: up to about 5 blocks
        /// round its middle), else a new find; fresh tells which.
        /// </summary>
        internal Find Notice(string ore, string rock, BlockPos p, string by, ref bool fresh)
        {
            Find near = null;
            double best = double.MaxValue;
            foreach (Find f in finds)
            {
                if (f.Ore != ore) continue;
                foreach (int[] s in f.Spots)
                {
                    if (s[0] == p.X && s[1] == p.Y && s[2] == p.Z)
                    {
                        if (s[3] == 0) { s[3] = 1; dirty = true; }
                        return f;
                    }
                    double d = Math.Sqrt((s[0] - p.X) * (s[0] - p.X) + (s[2] - p.Z) * (s[2] - p.Z));
                    if (d <= 10 && Math.Abs(s[1] - p.Y) <= 8 && d < best) { best = d; near = f; }
                }
            }
            dirty = true;
            if (near != null)
            {
                near.Spots.Add(new[] { p.X, p.Y, p.Z, 1 });
                return near;
            }
            var nf = new Find
            {
                Id = nextId++, Ore = ore, Rock = rock, By = by, T = DateTimeOffset.UtcNow.ToUnixTimeSeconds(),
                Day = sapi.World.Calendar.TotalDays
            };
            nf.Spots.Add(new[] { p.X, p.Y, p.Z, 1 });
            finds.Add(nf);
            fresh = true;
            return nf;
        }

        /// <summary>No bit at p any more (picked up, or it rolled away).</summary>
        internal void Gone(BlockPos p)
        {
            foreach (Find f in finds)
            {
                foreach (int[] s in f.Spots)
                {
                    if (s[0] != p.X || s[1] != p.Y || s[2] != p.Z || s[3] == 0) continue;
                    s[3] = 0;
                    dirty = true;
                }
            }
        }

        /// <summary>The vein under a find seen at level y: kept at once, so a dig broken off goes straight back to it.</summary>
        internal void SetVein(Find f, int y)
        {
            if (f.VeinY == y) return;
            f.VeinY = y;
            dirty = true;
        }

        /// <summary>The shaft dug for a find, kept step by step: a dig broken off goes on down the same stairs.</summary>
        internal void SetShaft(Find f, int[] shaft)
        {
            f.Shaft = shaft;
            dirty = true;
        }

        /// <summary>The vein under a find dug: found at veinY (int.MinValue: none down there), got pieces of ore.</summary>
        internal void Dug(Find f, int veinY, int got, string by)
        {
            f.State = veinY == int.MinValue ? "empty" : "dug";
            if (veinY != int.MinValue) f.VeinY = veinY;
            f.Got += got;
            f.DugBy = by;
            f.DugT = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
            dirty = true;
        }

        internal bool Forget(int id)
        {
            Find f = Get(id);
            if (f == null) return false;
            finds.Remove(f);
            dirty = true;
            return true;
        }

        internal void SetNote(Find f, string note)
        {
            f.Note = string.IsNullOrWhiteSpace(note) ? null : note.Trim();
            dirty = true;
        }
    }

    /// <summary>
    /// Ore for the bots, as a player finds it: bits of ore lying on the ground are seen in passing (8 m round the bot)
    /// and remembered (OreFinds); "ores" looks for them and picks them up (the nuggets: the first copper of the stone
    /// age); "oredig" digs for the vein under a find the way a player does (a 2×2 spiral shaft down the column where a
    /// bit lay, whose blocks and walls show the vein; then the vein round it on that level), with a pickaxe that breaks
    /// the rock there (tier 2, copper, for all the rocks with copper).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        // ore → the metal it gives (for people and the agents); what=copper takes all the ores of copper
        static readonly string[][] OreMetals =
        {
            new[] { "nativecopper", "copper" }, new[] { "malachite", "copper" }, new[] { "cassiterite", "tin" },
            new[] { "sphalerite", "zinc" }, new[] { "bismuthinite", "bismuth" }, new[] { "galena", "lead" },
            new[] { "nativegold", "gold" }, new[] { "quartz_nativegold", "gold" }, new[] { "nativesilver", "silver" },
            new[] { "quartz_nativesilver", "silver" }, new[] { "limonite", "iron" }, new[] { "hematite", "iron" },
            new[] { "magnetite", "iron" }, new[] { "pentlandite", "nickel" }, new[] { "chromite", "chromium" },
            new[] { "ilmenite", "titanium" }, new[] { "rhodochrosite", "manganese" }, new[] { "lignite", "coal" },
            new[] { "bituminouscoal", "coal" }, new[] { "anthracite", "coal" }
        };

        internal static string MetalOfOre(string ore)
        {
            foreach (string[] m in OreMetals) if (m[0] == ore) return m[1];
            return null;
        }

        static string OreLabel(string ore)
        {
            string metal = MetalOfOre(ore);
            return ore + (metal != null && metal != ore ? " (" + metal + ")" : "");
        }

        static bool IsOreBit(Block b) => b != null && b.Id != 0 && b.Code != null && b.Code.Path.StartsWith("looseores-");

        /// <summary>
        /// Bits of ore lying on the land within r (a circle) of a point, nearest first: the game lays a bit on the ground
        /// at the column's terrain height of the world's making + 1, so only the few cells round that height (and round
        /// the rain height, the land as it is now) are looked at — a whole box 128 m wide would be millions of blocks.
        /// Columns not loaded are passed over.
        /// </summary>
        List<BlockPos> SurfaceBits(Vec3d around, int r, System.Func<Block, bool> match, int max)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize;
            var found = new List<BlockPos>();
            var dist = new List<double>();
            int x0 = (int)Math.Floor(around.X), z0 = (int)Math.Floor(around.Z);
            var pos = new BlockPos(0, 0, 0, 0);
            var ys = new List<int>();
            for (int x = x0 - r; x <= x0 + r; x++)
            {
                for (int z = z0 - r; z <= z0 + r; z++)
                {
                    double d = (double)(x - x0) * (x - x0) + (double)(z - z0) * (z - z0);
                    if (d > (double)r * r) continue;
                    IMapChunk mc = sapi.WorldManager.GetMapChunk((int)Math.Floor((double)x / cs), (int)Math.Floor((double)z / cs));
                    if (mc == null || mc.WorldGenTerrainHeightMap == null || mc.RainHeightMap == null) continue;
                    int idx = (((z % cs) + cs) % cs) * cs + (((x % cs) + cs) % cs);
                    int ground = mc.WorldGenTerrainHeightMap[idx], rain = mc.RainHeightMap[idx];
                    ys.Clear();
                    for (int y = ground - 1; y <= ground + 3; y++) ys.Add(y);
                    for (int y = rain - 1; y <= rain + 1; y++) if (y < ground - 1 || y > ground + 3) ys.Add(y);
                    foreach (int y in ys)
                    {
                        pos.Set(x, y, z);
                        Block b = ba.GetBlock(pos, BlockLayersAccess.Solid);
                        if (b == null || b.Id == 0 || !match(b)) continue;
                        int i = dist.Count;
                        while (i > 0 && dist[i - 1] > d) i--;
                        if (i >= max) break;
                        dist.Insert(i, d);
                        found.Insert(i, pos.Copy());
                        if (found.Count > max) { found.RemoveAt(max); dist.RemoveAt(max); }
                        break;
                    }
                }
            }
            return found;
        }

        /// <summary>The ores asked for: what=copper (every ore of copper), nativecopper, cassiterite|copper, all/none: null.</summary>
        static List<string> OreKinds(string what)
        {
            if (string.IsNullOrWhiteSpace(what) || what == "all" || what == "any") return null;
            var kinds = new List<string>();
            foreach (string w0 in what.ToLowerInvariant().Split('|', ','))
            {
                string w = w0.Trim();
                if (w.Length == 0) continue;
                bool metal = false;
                foreach (string[] m in OreMetals)
                {
                    if (m[1] != w) continue;
                    kinds.Add(m[0]);
                    metal = true;
                }
                if (!metal) kinds.Add(w);
            }
            return kinds;
        }

        /// <summary>A block of the vein of an ore: ore-{grade}-{ore}-{rock} or ore-{ore}-{rock}.</summary>
        static bool IsVeinOf(Block b, string ore)
        {
            if (b == null || b.Code == null || !b.Code.Path.StartsWith("ore-")) return false;
            return b.FirstCodePart(1) == ore || b.FirstCodePart(2) == ore;
        }

        // ---- seen in passing ----

        int oreTicks;

        /// <summary>Every 3 s: bits of ore lying round the bot (8 m, its own level ±3), as a player sees them in passing.</summary>
        void OreTick()
        {
            if (bot == null || !bot.Alive || ++oreTicks % 3 != 0) return;
            OreFinds mem = OreFinds.Of(sapi);
            if (mem == null || !mem.Loaded) return;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int bx = (int)Math.Floor(bot.ServerPos.X), by = (int)Math.Floor(bot.ServerPos.Y), bz = (int)Math.Floor(bot.ServerPos.Z);
            const int R = 8;
            var seen = new HashSet<long>();
            var p = new BlockPos(0, 0, 0, 0);
            for (int x = bx - R; x <= bx + R; x++)
            {
                for (int z = bz - R; z <= bz + R; z++)
                {
                    if ((x - bx) * (x - bx) + (z - bz) * (z - bz) > R * R) continue;
                    for (int y = by - 3; y <= by + 3; y++)
                    {
                        p.Set(x, y, z);
                        Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                        if (!IsOreBit(b)) continue;
                        seen.Add(Key(p));
                        bool fresh = false;
                        OreFinds.Find f = mem.Notice(b.FirstCodePart(1), b.FirstCodePart(2), p, botName, ref fresh);
                        if (fresh) EmitFind(f, p.Copy());
                    }
                }
            }
            // The bits of known finds in sight that are not there any more.
            foreach (OreFinds.Find f in mem.All)
            {
                foreach (int[] s in f.Spots)
                {
                    if (s[3] == 0 || Math.Abs(s[1] - by) > 3 || (s[0] - bx) * (s[0] - bx) + (s[2] - bz) * (s[2] - bz) > R * R) continue;
                    var sp = new BlockPos(s[0], s[1], s[2], 0);
                    if (!seen.Contains(Key(sp)) && sapi.World.BlockAccessor.GetChunkAtBlockPos(sp) != null) mem.Gone(sp);
                }
            }
        }

        void EmitFind(OreFinds.Find f, BlockPos p)
        {
            string text = "noticed " + OreLabel(f.Ore) + " lying on the ground at " + P(p) + " (find #" + f.Id + ", " + f.Rock
                + "): its vein lies 1-10 blocks straight below";
            var e = Ev("find");
            e["id"] = f.Id;
            e["ore"] = f.Ore;
            e["metal"] = MetalOfOre(f.Ore);
            e["rock"] = f.Rock;
            e["pos"] = Arr(p);
            e["text"] = text;
            Emit(e);
            sapi.Logger.Notification("[ClaudeBot] " + botName + ": " + text);
        }

        string DescribeFind(OreFinds.Find f, Vec3d from)
        {
            int[] s = f.NearestSpot(from);
            var sb = new StringBuilder();
            sb.Append('#').Append(f.Id).Append(' ').Append(OreLabel(f.Ore)).Append(" at ").Append(s[0]).Append(' ').Append(s[1]).Append(' ').Append(s[2])
              .Append(" (").Append(N(f.DistanceTo(from))).Append(" m), ").Append(f.Rock).Append(": ").Append(f.Spots.Count).Append(" bits seen");
            if (f.Lying > 0) sb.Append(", ").Append(f.Lying).Append(" still lying");
            sb.Append("; noticed by ").Append(f.By).Append(' ').Append(DateTimeOffset.FromUnixTimeSeconds((long)f.T).ToLocalTime().ToString("dd.MM HH:mm"));
            if (f.State == "dug") sb.Append("; dug by ").Append(f.DugBy).Append(": the vein at y ").Append(f.VeinY).Append(", got ").Append(f.Got).Append(" pieces of ore");
            else if (f.State == "empty") sb.Append("; dug by ").Append(f.DugBy).Append(": no vein under it");
            else sb.Append("; not dug: the vein lies 1-10 blocks straight below (oredig find=").Append(f.Id).Append(", a copper pickaxe or better)");
            if (f.Note != null) sb.Append("; note: ").Append(f.Note);
            return sb.ToString();
        }

        /// <summary>
        /// Order "finds" [what=copper] [n=10]: the remembered finds of ore, nearest first. forget=N drops one,
        /// find=N note=... writes a note to it.
        /// </summary>
        string FindsOrder(JObject o)
        {
            OreFinds mem = OreFinds.Of(sapi);
            if (mem == null || !mem.Loaded) throw new TaskFail("the world is not loaded yet");
            if (o["forget"] != null)
            {
                int id = (int)o["forget"];
                return mem.Forget(id) ? "forgot find #" + id : "no find #" + id;
            }
            // find=N dug=true [vein=Y] [got=K] [by=Name] [note=...]: the vein under it taken another way — by the vein's plan
            // (veinjob.py) from a shaft or a working beside it (19.11 «Проба» e240: find #23 stayed «not dug» after its vein was
            // taken whole on 14.11, and `oredig find=23` went down the worked-out ground three times, «no path»).
            if (o["dug"] != null && ((bool?)o["dug"] ?? false))
            {
                OreFinds.Find df = o["find"] != null ? mem.Get((int)o["find"]) : null;
                if (df == null) throw new TaskFail("find=N of the find whose vein was taken");
                if (df.State == "dug" || df.State == "empty") return "find #" + df.Id + " is written dug already";
                mem.Dug(df, (int?)o["vein"] ?? int.MinValue, Math.Max(0, (int?)o["got"] ?? 0), (string)o["by"] ?? botName);
                if (o["note"] != null) mem.SetNote(df, (string)o["note"]);
                return "find #" + df.Id + " written dug" + (o["note"] != null ? ": " + (string)o["note"] : "");
            }
            if (o["note"] != null)
            {
                OreFinds.Find nf = o["find"] != null ? mem.Get((int)o["find"]) : null;
                if (nf == null) throw new TaskFail("find=N of the find to note");
                mem.SetNote(nf, (string)o["note"]);
                return "noted on find #" + nf.Id;
            }
            List<string> kinds = OreKinds((string)o["what"]);
            Vec3d from = bot != null ? bot.ServerPos.XYZ : lastPos ?? new Vec3d();
            var list = new List<OreFinds.Find>();
            foreach (OreFinds.Find f in mem.All) if (kinds == null || kinds.Contains(f.Ore)) list.Add(f);
            if (list.Count == 0) return "no ore found yet" + (kinds != null ? " of " + string.Join("|", kinds.ToArray()) : "")
                + ": bits of ore lying on the ground show a vein 1-10 blocks under them (ores looks for them round the bot)";
            list.Sort((a, b) => a.DistanceTo(from).CompareTo(b.DistanceTo(from)));
            int n = Math.Max(1, (int?)o["n"] ?? 10);
            var sb = new StringBuilder();
            for (int i = 0; i < list.Count && i < n; i++) sb.Append(DescribeFind(list[i], from)).Append('\n');
            if (list.Count > n) sb.Append("... and ").Append(list.Count - n).Append(" more\n");
            return sb.ToString().TrimEnd('\n');
        }

        /// <summary>
        /// Job "ores" [what=copper|tin|...|all] [r=24] [take=true] [n=32] [x= z=]: bits of ore lying on the ground round
        /// the bot (or round x z, gone to first): remembered as finds, and picked up (take=false: only looked at), the
        /// nuggets into the bag. Under every place with bits lies its vein, 1-10 blocks down.
        /// </summary>
        IEnumerable<object> OresSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            OreFinds mem = OreFinds.Of(sapi);
            if (mem == null || !mem.Loaded) throw new TaskFail("the world is not loaded yet");
            Vec3d at = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ.Clone();
            // Wider than 48 the land is looked at only where bits lie (SurfaceBits): a scouting trip sees 128 m round.
            int r = Math.Max(4, Math.Min(128, (int?)o["r"] ?? 24));
            bool surface = (bool?)o["surface"] ?? r > 48;
            if (!surface) r = Math.Min(48, r);
            List<string> kinds = OreKinds((string)o["what"]);
            bool take = (bool?)o["take"] ?? true;
            int n = Math.Max(1, Math.Min(64, (int?)o["n"] ?? 32));
            if (HorizDist(bot.ServerPos.XYZ, at) > 8)
            {
                Progress("going to look for ore round " + P(at));
                foreach (object s in WalkTo(at, 4)) yield return s;
            }
            int cx = (int)Math.Floor(at.X), cz = (int)Math.Floor(at.Z);
            for (int i = 0; i < 40 && LoadArea(cx - r, cz - r, cx + r, cz + r) > 0; i++) yield return 0.25;
            System.Func<Block, bool> wanted = b => IsOreBit(b) && (kinds == null || kinds.Contains(b.FirstCodePart(1)));
            List<BlockPos> bits = surface ? SurfaceBits(at, r, wanted, 400) : FindBlocks(at, r, 8, wanted, 400);
            if (bits.Count == 0)
            {
                job.Status = "no ore lying on the ground within " + r + " m" + (kinds != null ? " (" + string.Join("|", kinds.ToArray()) + ")" : "");
                yield break;
            }
            // Remembered, place by place.
            var ids = new List<int>();
            var counts = new List<int>();
            foreach (BlockPos p in bits)
            {
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                bool fresh = false;
                OreFinds.Find f = mem.Notice(b.FirstCodePart(1), b.FirstCodePart(2), p, botName, ref fresh);
                if (fresh) EmitFind(f, p);
                int i = ids.IndexOf(f.Id);
                if (i < 0) { ids.Add(f.Id); counts.Add(1); }
                else counts[i]++;
            }
            var places = new List<string>();
            for (int i = 0; i < ids.Count; i++)
            {
                OreFinds.Find f = mem.Get(ids[i]);
                int[] s = f.NearestSpot(at);
                places.Add("#" + f.Id + " " + OreLabel(f.Ore) + " at " + s[0] + " " + s[1] + " " + s[2] + ": " + counts[i]);
            }
            string seen = bits.Count + " bits of ore in " + ids.Count + (ids.Count == 1 ? " place" : " places") + " (" + string.Join("; ", places.ToArray()) + ")";
            string vein = "; a vein lies 1-10 blocks straight below each place: oredig find=N with a copper pickaxe or better";
            if (!take)
            {
                job.Status = seen + vein;
                yield break;
            }
            // Picked up as a player picks them, nearest first.
            Vec3d me = bot.ServerPos.XYZ;
            bits.Sort((a, b) => (Sq(a.X + 0.5 - me.X) + Sq(a.Z + 0.5 - me.Z)).CompareTo(Sq(b.X + 0.5 - me.X) + Sq(b.Z + 0.5 - me.Z)));
            var cells = new JArray();
            for (int i = 0; i < bits.Count && i < n; i++) cells.Add(Arr(bits[i]));
            Dictionary<string, int> before = Carried();
            string fail = null;
            IEnumerator<object> dig = DigSkill(new JObject { ["cells"] = cells, ["only"] = "looseores", ["pickup"] = true, ["for"] = o["for"] }).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!dig.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    fail = f.Message;
                    break;
                }
                yield return dig.Current;
            }
            string dug = job.Status ?? "";
            int left = 0;
            foreach (BlockPos p in bits)
            {
                if (IsOreBit(ba.GetBlock(p, BlockLayersAccess.Solid))) left++;
                else mem.Gone(p);
            }
            bool full = dug.Contains("bag is full") || (fail != null && fail.Contains("bag is full"));
            job.Status = seen + "; picked up " + (bits.Count - left) + ", got " + Gained(before) + (left > 0 ? "; " + left + " still lying" : "")
                + (full ? "; my bag is full: the nuggets that did not go in lie where the bits were" : "")
                + (fail != null && !full ? " (" + fail + ")" : "") + vein + "; " + CarriedText();
        }

        /// <summary>The pickaxe tier the rock and the vein of a find need (tier 2, copper, for every rock with copper).</summary>
        int TierFor(OreFinds.Find f)
        {
            int need = 0;
            Block rock = sapi.World.GetBlock(new AssetLocation("game:rock-" + f.Rock));
            if (rock != null) need = Math.Max(need, rock.RequiredMiningTier);
            foreach (string grade in new[] { "poor-", "medium-", "rich-", "bountiful-", "" })
            {
                Block ob = sapi.World.GetBlock(new AssetLocation("game:ore-" + grade + f.Ore + "-" + f.Rock));
                if (ob == null) continue;
                need = Math.Max(need, ob.RequiredMiningTier);
                break;
            }
            return need;
        }

        /// <summary>The best pickaxe the bot carries: its tier, 0 for none.</summary>
        int PickaxeTier()
        {
            int best = 0;
            ItemSlot hand = bot.RightHandItemSlot;
            if (!hand.Empty && IsToolOf(hand.Itemstack, EnumTool.Pickaxe)) best = hand.Itemstack.Collectible.ToolTier;
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty || !IsToolOf(bag[i].Itemstack, EnumTool.Pickaxe)) continue;
                best = Math.Max(best, bag[i].Itemstack.Collectible.ToolTier);
            }
            return best;
        }

        /// <summary>The find an order means: find=N, else the one nearest to x z (16 m), else the nearest one not dug yet.</summary>
        OreFinds.Find WhichFind(JObject o, OreFinds mem)
        {
            JToken id = o["find"];           // not "id": that is the order's own
            if (id != null)
            {
                OreFinds.Find f = mem.Get((int)id);
                if (f == null) throw new TaskFail("no find #" + id + " (finds lists them)");
                return f;
            }
            Vec3d from = o["x"] != null && o["z"] != null ? new Vec3d((double)o["x"], 0, (double)o["z"]) : bot.ServerPos.XYZ;
            List<string> kinds = OreKinds((string)o["what"]);
            OreFinds.Find best = null;
            double bd = double.MaxValue;
            foreach (OreFinds.Find f in mem.All)
            {
                if (kinds != null && !kinds.Contains(f.Ore)) continue;
                if (o["x"] == null && f.State != "seen") continue;
                double d = f.DistanceTo(from);
                if (d < bd) { bd = d; best = f; }
            }
            if (best == null || (o["x"] != null && bd > 16)) throw new TaskFail("no find of ore " + (o["x"] != null ? "within 16 m of there" : "left to dig")
                + ": bits of ore lying on the ground show where a vein is (ores looks for them, finds lists what is known)");
            return best;
        }

        /// <summary>
        /// Job "oredig" find=N (or x= z= by a find, or the nearest find not dug) [depth=10] [n=40]: digs for the vein under
        /// a find as a player does: a 2×2 spiral shaft down from the column where a bit lay, step by step (each step one
        /// down, three blocks of room), looking at what it digs and at the walls it opens; at the vein it mines the vein
        /// round it on that level (r 6, up to n blocks) and picks up the ore. Needs a pickaxe for the rock there
        /// (tier 2: copper or better). The shaft stays as a way down.
        /// </summary>
        IEnumerable<object> OreDigSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            OreFinds mem = OreFinds.Of(sapi);
            if (mem == null || !mem.Loaded) throw new TaskFail("the world is not loaded yet");
            OreFinds.Find f = WhichFind(o, mem);
            int depth = Math.Max(3, Math.Min(16, (int?)o["depth"] ?? 10));
            int n = Math.Max(1, Math.Min(96, (int?)o["n"] ?? 40));
            string forPlayer = ForPlayer(o);
            int need = TierFor(f);
            int have = PickaxeTier();
            if (have == 0)
            {
                // Maybe one lies about or waits in a chest nearby.
                IEnumerator<object> fetch = Fetch("pickaxe").GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!fetch.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;
                    }
                    yield return fetch.Current;
                }
                have = PickaxeTier();
            }
            if (have < need)
            {
                throw new TaskFail((have == 0 ? "no pickaxe" : "my best pickaxe is tier " + have) + ": the " + f.Rock + " and the vein of "
                    + OreLabel(f.Ore) + " under find #" + f.Id + " need tier " + need + " (copper or better). Copper for one: the nuggets of the "
                    + "bits on the ground (ores), a pickaxe mold (form what=pickaxe, kiln), smelt, then craft the pickaxe");
            }
            // The shaft: the one dug for this find before (a dig broken off goes on down the same stairs), else the column
            // under the bit nearest to the bot (the vein is straight below it) and the three beside it on the bot's side.
            int sx, sz, gy;
            int[][] cols = null;
            if (f.Shaft != null)
            {
                sx = f.Shaft[0];
                sz = f.Shaft[1];
                gy = f.Shaft[2];
                cols = ShaftColumns(sx, sz, f.Shaft[3], f.Shaft[4]);
            }
            else
            {
                int[] spot = f.NearestSpot(bot.ServerPos.XYZ);
                sx = spot[0];
                sz = spot[2];
                gy = spot[1] - 1;
            }
            var top = new Vec3d(sx + 0.5, gy + 1, sz + 0.5);
            if (bot.ServerPos.Y > gy + 0.5 && HorizDist(bot.ServerPos.XYZ, top) > 2.5)
            {
                Progress("going to find #" + f.Id + " at " + sx + " " + (gy + 1) + " " + sz);
                foreach (object s in WalkTo(top, 2)) yield return s;
            }
            for (int i = 0; i < 40 && LoadArea(sx - 8, sz - 8, sx + 8, sz + 8) > 0; i++) yield return 0.25;
            if (cols == null)
            {
                string refused = null;
                int ox = bot.ServerPos.X >= sx + 0.5 ? 1 : -1, oz = bot.ServerPos.Z >= sz + 0.5 ? 1 : -1;
                int[][] turns = { new[] { ox, oz }, new[] { -ox, oz }, new[] { ox, -oz }, new[] { -ox, -oz } };
                foreach (int[] t in turns)
                {
                    int[][] c = ShaftColumns(sx, sz, t[0], t[1]);
                    string why = null;
                    foreach (int[] col in c)
                    {
                        for (int y = gy + 2; y >= gy - depth && why == null; y--)
                        {
                            var p = new BlockPos(col[0], y, col[1], 0);
                            Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                            if (b == null || b.Id == 0) continue;
                            string w = DigRefusal(p, b, null, null, forPlayer);
                            if (w != null) why = w.Length > 0 ? w : "cannot dig at " + P(p);
                        }
                    }
                    if (why == null)
                    {
                        cols = c;
                        mem.SetShaft(f, new[] { sx, sz, gy, t[0], t[1], 0 });
                        break;
                    }
                    if (refused == null) refused = why;
                }
                if (cols == null) throw new TaskFail("cannot dig a shaft at find #" + f.Id + ": " + refused);
            }
            ClearShaftMouth(cols, gy);
            System.Func<Block, bool> isVein = b => IsVeinOf(b, f.Ore);
            Dictionary<string, int> before = Carried();
            var mid = new Vec3d(sx + 0.5, gy - depth / 2.0, sz + 0.5);
            int span = depth + 6;
            HashSet<long> lying = LyingAround(mid, span);
            // A vein seen before (a dig broken off, or more of it to take): straight to it, down the shaft there is.
            int veinY = f.VeinY, dug = 0, bottom = gy + 1 - f.Shaft[5];
            string stopped = null;
            if (veinY != int.MinValue) Progress("the vein of " + OreLabel(f.Ore) + " under find #" + f.Id + " is at y " + veinY + ": going back to it");
            for (int k = 1; k <= depth && veinY == int.MinValue && stopped == null; k++)
            {
                int[] c = cols[(k - 1) % 4];
                int feet = gy + 1 - k;
                // Three blocks of room over each step, top down: the way down and back up.
                for (int y = feet + 2; y >= feet && stopped == null; y--)
                {
                    var p = new BlockPos(c[0], y, c[1], 0);
                    Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                    if (b == null || b.Id == 0) continue;
                    // Later turns of the spiral pass below earlier steps.
                    // Loose strata cannot hang over that opening: stop before
                    // removing their support, while the way back still exists.
                    bool supportsStep = false;
                    for (int earlier = 1; earlier < k; earlier++)
                    {
                        int[] ec = cols[(earlier - 1) % 4];
                        int floorY = gy - earlier;
                        if (ec[0] != p.X || ec[1] != p.Z || p.Y >= floorY) continue;
                        Block floor = ba.GetBlock(new BlockPos(ec[0], floorY, ec[1], 0), BlockLayersAccess.Solid);
                        if (floor.HasBehavior("UnstableFalling", sapi.ClassRegistry)) supportsStep = true;
                    }
                    if (supportsStep)
                    {
                        stopped = "the shaft needs firm lining before digging under a loose step at " + P(p);
                        break;
                    }
                    string why = DigRefusal(p, b, null, null, forPlayer);
                    if (why != null)
                    {
                        stopped = why.Length > 0 ? why : "cannot dig at " + P(p);
                        break;
                    }
                    bool vein = isVein(b);
                    var outcome = new string[2];
                    foreach (object s in DigBlock(p, outcome)) yield return s;
                    if (outcome[1] != null) { stopped = outcome[1]; break; }
                    if (ba.GetBlock(p, BlockLayersAccess.Solid).Id != 0)
                    {
                        stopped = "could not dig " + P(p) + (outcome[0] != null ? ": " + outcome[0] : "");
                        break;
                    }
                    dug++;
                    if (vein && (veinY == int.MinValue || y < veinY)) veinY = y;
                }
                if (stopped != null) break;
                for (int y = feet; y <= feet + 2; y++)
                {
                    if (ba.GetBlock(new BlockPos(c[0], y, c[1], 0), BlockLayersAccess.Fluid).Id != 0) stopped = "water came into the shaft at y " + y;
                }
                if (stopped != null) break;
                if (k > f.Shaft[5]) mem.SetShaft(f, new[] { f.Shaft[0], f.Shaft[1], f.Shaft[2], f.Shaft[3], f.Shaft[4], k });
                bottom = feet;
                // What the open step shows: its floor and its walls out of the shaft, lowest first.
                int seen = VeinInSight(cols, c, feet, isVein);
                if (seen != int.MinValue && (veinY == int.MinValue || seen < veinY)) veinY = seen;
                if (veinY != int.MinValue) break;
                Progress("shaft at find #" + f.Id + ": " + k + " down, y " + feet + ", no " + f.Ore + " yet");
                if (bot.ServerPos.Y < feet + 0.5) continue;        // already down there (a dig broken off, gone on from below)
                string fail = null;
                IEnumerator<object> walk = WalkTo(new Vec3d(c[0] + 0.5, feet, c[1] + 0.5), 0.8).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail wf)
                    {
                        fail = wf.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                // Left on the rim of the step, a block over it (e240: «no path», or «arrived» up there): off the edge.
                if (bot.ServerPos.Y >= feet + 0.5)
                {
                    var down = new bool[1];
                    foreach (object s in OffTheRim(new Vec3d(c[0] + 0.5, feet, c[1] + 0.5), 0.8, down)) yield return s;
                    if (down[0]) fail = null;
                }
                if (fail != null) stopped = "cannot get down the shaft: " + fail;
            }
            string mined = "";
            if (veinY != int.MinValue)
            {
                mem.SetVein(f, veinY);
                Progress("found the vein of " + OreLabel(f.Ore) + " at y " + veinY + " under find #" + f.Id + ": following it");
                // The floors of the steps stay: else a step grows too high to climb back up.
                var protect = new HashSet<long>();
                for (int k = 1; k <= f.Shaft[5]; k++)
                {
                    int[] c = cols[(k - 1) % 4];
                    protect.Add(Key(new BlockPos(c[0], gy - k, c[1], 0)));
                    Block floor = ba.GetBlock(new BlockPos(c[0], gy - k, c[1], 0), BlockLayersAccess.Solid);
                    if (floor.HasBehavior("UnstableFalling", sapi.ClassRegistry))
                    {
                        // A gravel step also needs its supporting column. Merely
                        // protecting the step itself let find32 collapse above us.
                        for (int y = veinY - 1; y < gy - k; y++)
                            protect.Add(Key(new BlockPos(c[0], y, c[1], 0)));
                    }
                }
                int[] landing = cols[(Math.Max(1, f.Shaft[5]) - 1) % 4];
                var counts = new int[1];
                var veinStop = new string[1];
                foreach (object s in FollowVein(f.Ore, veinY, landing, gy + 1 - f.Shaft[5], n, protect, forPlayer, counts, veinStop)) yield return s;
                mined = "; took " + counts[0] + " blocks of the vein" + (veinStop[0] != null ? " (" + veinStop[0] + ")" : "");
            }
            var swept = new string[2];
            foreach (object s in SweepUp(lying, mid, span, swept)) yield return s;
            // The ore lying in the shaft and the vein's galleries is this dig's (an earlier part of it broken off): taken too.
            string oreCode = f.Ore;
            System.Func<ItemStack, bool> isOre = st => st.Collectible.Code.Path.StartsWith("nugget-" + oreCode)
                || (st.Collectible.Code.Path.StartsWith("ore-") && st.Collectible.Code.Path.Contains("-" + oreCode + "-"));
            for (int guard = 0; guard < 32 && swept[1] == null; guard++)
            {
                List<EntityItem> left = GroundItems(mid, span, isOre);
                left.RemoveAll(e => HorizDist(e.ServerPos.XYZ, mid) > 8 || e.ServerPos.Y > gy + 2);
                if (left.Count == 0) break;
                string fail = null;
                IEnumerator<object> take = PickUp(left[0]).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!take.MoveNext()) break;
                    }
                    catch (TaskFail pf)
                    {
                        fail = pf.Message;
                        break;
                    }
                    yield return take.Current;
                }
                if (fail != null) swept[1] = fail;
                else if (left[0].Alive) break;              // could not get at it
            }
            int got = 0;
            Dictionary<string, int> after = Carried();
            foreach (KeyValuePair<string, int> kv in after)
            {
                if (!kv.Key.Contains("ore-") && !kv.Key.Contains("nugget-")) continue;
                int had;
                before.TryGetValue(kv.Key, out had);
                if (kv.Value > had) got += kv.Value - had;
            }
            if (veinY != int.MinValue || stopped == null) mem.Dug(f, veinY, got, botName);
            foreach (object s in LeaveOreShaft(cols, gy, f.Shaft[5])) yield return s;
            string shaft = "find #" + f.Id + ": a shaft of " + dug + " blocks down to y " + bottom + " at " + sx + " " + sz;
            if (veinY == int.MinValue && stopped != null) throw new TaskFail(shaft + ", stopped: " + stopped + "; got " + Gained(before));
            job.Status = shaft + (veinY != int.MinValue ? "; the vein of " + OreLabel(f.Ore) + " at y " + veinY : "; no vein of " + f.Ore
                + " down to y " + (gy - depth) + " (the bit may have rolled there; other spots of the find may do)")
                + mined + "; got " + Gained(before) + " (" + got + " pieces of ore)" + (stopped != null ? " (" + stopped + ")" : "")
                + (swept[1] != null ? "; not all picked up: " + swept[1] : "") + "; " + CarriedText();
        }

        /// <summary>
        /// Climb every actual step before reporting the mining trip complete.
        /// RouteSkill's loose intermediate points can skip a step in this tight
        /// spiral, so use short, precise walks and verify the reached height.
        /// </summary>
        IEnumerable<object> LeaveOreShaft(int[][] cols, int gy, int depth)
        {
            if (bot.ServerPos.Y >= gy + 0.75) yield break;
            Progress("returning up the shaft with the ore");
            for (int k = depth; k >= 1; k--)
            {
                int[] c = cols[(k - 1) % 4];
                int feet = gy + 1 - k;
                if (bot.ServerPos.Y > feet + 0.5) continue;
                var step = new Vec3d(c[0] + 0.5, feet, c[1] + 0.5);
                foreach (object s in WalkTo(step, 0.05)) yield return s;
                if (Math.Abs(bot.ServerPos.Y - feet) > 0.4 || HorizDist(bot.ServerPos.XYZ, step) > 0.65)
                    throw new TaskFail("the shaft exit needs repair at " + P(step) + "; ore retained, still at " + P(bot.ServerPos.XYZ));
            }
            // Step out beside the mouth onto real ground, not over its hole.
            var exits = new List<BlockPos>();
            foreach (int[] c in cols)
            {
                foreach (BlockFacing face in BlockFacing.HORIZONTALS)
                {
                    var p = new BlockPos(c[0] + face.Normali.X, gy + 1, c[1] + face.Normali.Z, 0);
                    if (Standable(p) && !FireAt(sapi.World.BlockAccessor, p.X, p.Y, p.Z)) exits.Add(p);
                }
            }
            exits.Sort((a, b) => bot.ServerPos.XYZ.SquareDistanceTo(a.X + 0.5, a.Y, a.Z + 0.5)
                .CompareTo(bot.ServerPos.XYZ.SquareDistanceTo(b.X + 0.5, b.Y, b.Z + 0.5)));
            if (exits.Count == 0) throw new TaskFail("no firm ground beside the shaft mouth; ore retained");
            BlockPos exit = exits[0];
            foreach (object s in WalkTo(new Vec3d(exit.X + 0.5, exit.Y, exit.Z + 0.5), 0.05)) yield return s;
            if (bot.ServerPos.Y < gy + 0.75) throw new TaskFail("still below the shaft mouth; ore retained");
        }

        /// <summary>
        /// The vein round the bottom of a shaft, taken as a player follows one: a way in at the vein's level first (two
        /// blocks high beside the last step, when none of it is in sight yet), then block by block what is in sight (an
        /// open face), nearest first; a block of it at the level one stands on is dug with the one over it, a room to step
        /// in, so the next ones come into sight. Never a step's floor. counts[0]: blocks of the vein taken.
        /// </summary>
        IEnumerable<object> FollowVein(string ore, int V, int[] landing, int L, int n, HashSet<long> protect, string forPlayer, int[] counts, string[] stop)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            System.Func<Block, bool> isVein = b => IsVeinOf(b, ore);
            var around = new Vec3d(landing[0] + 0.5, V, landing[1] + 0.5);
            System.Func<BlockPos> inSight = null;
            var tried = new HashSet<long>();
            inSight = () =>
            {
                BlockPos best = null;
                double bd = double.MaxValue;
                Vec3d me = bot.ServerPos.XYZ;
                foreach (BlockPos p in FindBlocks(around, 6, 3, isVein, 256))
                {
                    // Leave the gallery floor in place. Taking V-1 dropped the
                    // miner two blocks below the last step and cut off the exit.
                    if (p.Y < V || p.Y > V + 1 || tried.Contains(Key(p)) || protect.Contains(Key(p)) || !Exposed(p)) continue;
                    double d = Sq(p.X + 0.5 - me.X) + Sq(p.Y + 0.5 - me.Y) + Sq(p.Z + 0.5 - me.Z);
                    if (d < bd) { bd = d; best = p; }
                }
                return best;
            };
            // A way in from the last step (feet at L) to the vein's level V: a cell beside the step open from the lower of
            // the two up to over the head at L (one passes over at the step's height, then steps down or up). Dug if there
            // is none yet.
            int lo = Math.Min(V, L), hi = Math.Max(V + 1, L + 1);
            int[][] sides = { new[] { 1, 0 }, new[] { -1, 0 }, new[] { 0, 1 }, new[] { 0, -1 } };
            bool wayIn = false;
            foreach (int[] d in sides)
            {
                bool open = true;
                for (int y = lo; y <= hi && open; y++) open = ba.GetBlock(new BlockPos(landing[0] + d[0], y, landing[1] + d[1], 0), BlockLayersAccess.Solid).Id == 0;
                if (open) { wayIn = true; break; }
            }
            foreach (int[] d in sides)
            {
                if (wayIn) break;
                bool ok = true;
                for (int y = hi; y >= lo && ok; y--)
                {
                    var c = new BlockPos(landing[0] + d[0], y, landing[1] + d[1], 0);
                    Block b = ba.GetBlock(c, BlockLayersAccess.Solid);
                    if (b == null || b.Id == 0) continue;
                    // A block the pickaxe cannot take (quartz by the copper): this side is no way in, another one is tried
                    // (11.10 find #5: «took 0 blocks of the vein (my pickaxe-copper is too weak for ore-quartz-claystone)»).
                    if (protect.Contains(Key(c)) || DigRefusal(c, b, null, null, forPlayer) != null || TooHard(new List<BlockPos> { c }) != null)
                    {
                        ok = false;
                        break;
                    }
                    bool vein = isVein(b);
                    var outcome = new string[2];
                    foreach (object s in DigBlock(c, outcome)) yield return s;
                    if (outcome[1] != null) { stop[0] = outcome[1]; yield break; }
                    if (ba.GetBlock(c, BlockLayersAccess.Solid).Id != 0) { ok = false; break; }
                    if (vein) counts[0]++;
                }
                wayIn = ok;
            }
            for (int guard = 0; guard < n * 4 + 20 && counts[0] < n; guard++)
            {
                BlockPos target = inSight();
                if (target == null) break;
                tried.Add(Key(target));
                Block tb = ba.GetBlock(target, BlockLayersAccess.Solid);
                if (DigRefusal(target, tb, null, null, forPlayer) != null || TooHard(new List<BlockPos> { target }) != null) continue;
                var outcome = new string[2];
                foreach (object s in DigBlock(target, outcome)) yield return s;
                if (outcome[1] != null) { stop[0] = outcome[1]; yield break; }
                if (ba.GetBlock(target, BlockLayersAccess.Solid).Id != 0) continue;
                counts[0]++;
                // At the level one stands on: the block over it too, a room to step in and see on from.
                if (target.Y == V)
                {
                    var head = target.UpCopy();
                    Block hb = ba.GetBlock(head, BlockLayersAccess.Solid);
                    if (hb != null && hb.Id != 0 && !protect.Contains(Key(head)) && DigRefusal(head, hb, null, null, forPlayer) == null
                        && TooHard(new List<BlockPos> { head }) == null)
                    {
                        bool vein = isVein(hb);
                        foreach (object s in DigBlock(head, outcome)) yield return s;
                        if (outcome[1] != null) { stop[0] = outcome[1]; yield break; }
                        if (vein && ba.GetBlock(head, BlockLayersAccess.Solid).Id == 0) counts[0]++;
                    }
                }
                if (counts[0] % 4 == 0) Progress("the vein: " + counts[0] + " blocks of " + ore + " so far");
            }
            // Every cell of the gallery beside the last step open up to over the head at the step (L+1): a body rising
            // over the step's edge, or coming down past it, needs three blocks of room there, not the gallery's two.
            foreach (int[] d in sides)
            {
                if (ba.GetBlock(new BlockPos(landing[0] + d[0], V, landing[1] + d[1], 0), BlockLayersAccess.Solid).Id != 0) continue;
                for (int y = V + 1; y <= hi; y++)
                {
                    var c = new BlockPos(landing[0] + d[0], y, landing[1] + d[1], 0);
                    Block b = ba.GetBlock(c, BlockLayersAccess.Solid);
                    if (b == null || b.Id == 0) continue;
                    if (protect.Contains(Key(c)) || DigRefusal(c, b, null, null, forPlayer) != null || TooHard(new List<BlockPos> { c }) != null) break;
                    var outcome = new string[2];
                    foreach (object s in DigBlock(c, outcome)) yield return s;
                    if (outcome[1] != null) { stop[0] = outcome[1]; yield break; }
                    if (ba.GetBlock(c, BlockLayersAccess.Solid).Id != 0) break;
                }
            }
        }

        /// <summary>
        /// The snow round the top of a shaft goes (as a player clears a way out): from the first step, a block down, the
        /// ground with a layer of snow on it is more than the body steps up.
        /// </summary>
        void ClearShaftMouth(int[][] cols, int gy)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int[][] sides = { new[] { 1, 0 }, new[] { -1, 0 }, new[] { 0, 1 }, new[] { 0, -1 }, new[] { 0, 0 } };
            foreach (int[] c in cols)
            {
                foreach (int[] d in sides)
                {
                    var p = new BlockPos(c[0] + d[0], gy + 1, c[1] + d[1], 0);
                    Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                    if (b == null || b.Code == null) continue;
                    string path = b.Code.Path;
                    if (!path.StartsWith("snowlayer") && !(path.StartsWith("tallgrass-") && path.Contains("-snow"))) continue;
                    if (WorkBlocked(p, talkPartner) != null) continue;
                    ba.SetBlock(0, p);
                    ba.MarkBlockDirty(p);
                }
            }
        }

        /// <summary>The columns of a 2×2 spiral shaft: the bit's column first, then round the square turning tx, tz.</summary>
        static int[][] ShaftColumns(int sx, int sz, int tx, int tz) =>
            new[] { new[] { sx, sz }, new[] { sx + tx, sz }, new[] { sx + tx, sz + tz }, new[] { sx, sz + tz } };

        /// <summary>The lowest level of the vein the open step shows: its floor, then its walls out of the shaft from the feet up.</summary>
        int VeinInSight(int[][] cols, int[] c, int feet, System.Func<Block, bool> isVein)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int[][] sides = { new[] { 1, 0 }, new[] { -1, 0 }, new[] { 0, 1 }, new[] { 0, -1 } };
            if (isVein(ba.GetBlock(new BlockPos(c[0], feet - 1, c[1], 0), BlockLayersAccess.Solid))) return feet - 1;
            for (int y = feet; y <= feet + 2; y++)
            {
                foreach (int[] d in sides)
                {
                    int x = c[0] + d[0], z = c[1] + d[1];
                    bool inShaft = false;
                    foreach (int[] s in cols) if (s[0] == x && s[1] == z) inShaft = true;
                    if (inShaft) continue;
                    if (isVein(ba.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Solid))) return y;
                }
            }
            return int.MinValue;
        }
    }
}
