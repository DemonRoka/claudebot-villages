using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Livestock as players get it in 1.22 (02.11, the player's task «голод как у игрока», docs/food-survival.md §4, §7):
    ///  - a pit trap: a pit two blocks deep (three for sheep, four for goats: their stepHeight is 2.13 and 3.13) with a small
    ///    trough at its bottom. A creature that eats from troughs (AiTaskSeekFoodAndEat: the nearest food POI within 48 m)
    ///    walks to the trough and drops in — the path search goes down up to 4 blocks — and cannot climb out: pigs,
    ///    chickens, hares step 1.13. Pigs go into no basket trap at all (trapChance 0). The pit is then their pen: the trough
    ///    fed, a hen box set in it for the hens. The bot digs it from the rim and never stands in it;
    ///  - eggs: a hen lays after eating 3 portions, into a hen box (nest POI) within 42 m, else on the ground (a block
    ///    egg-chicken-N that is gone in 72 game hours). Taken from the hen box as a player's right click takes them, from
    ///    the ground as a player picks the block up; fertile ones (with a chick in them) are left while the flock is small;
    ///  - creatures think and move only near a player (EntityBehaviorTaskAI wants State Active, physics IsTracked). Near a
    ///    resident's pit, basket trap or hen box they live while a resident is about (AwakeNear) — as they would round a
    ///    player at home: no trap, trough or nest works otherwise in a village nobody plays in (Rope.cs MoveCreature).
    /// Orders: pittrap [x= z=] [r=6] [size=1|2] [depth=2..4] — dig one where told (the trough from the bag goes in);
    /// pittrap pos=<its trough> put=henbox — a block from the bag set on the pit's floor from the rim;
    /// pittraps [r=96] [any=true] — the pits, what is in their troughs and who sits in them;
    /// eggs [r=16] [all=true] — the eggs of the hen boxes and the ground round about into the bag.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int PitSearchMax = 16;
        const double AwakeNear = 96, AwakeR = 32;        // a resident this near a pit, trap or nest: the creatures round it live
        const int AwakeMost = 24;                        // creatures kept awake at once, at most (the server's ticks)
        const int FlockWant = 8;                         // chickens about a nest under this: its fertile eggs are left to hatch

        // ---- the ledgers: claudebots/pittraps.json ("x,y,z" of the trough → bot, cells, depth, t) and nests.json ----

        static readonly Dictionary<string, JObject> pitTraps = new Dictionary<string, JObject>();
        static readonly Dictionary<string, JObject> nests = new Dictionary<string, JObject>();
        static string pitTrapsPath, nestsPath;

        static void LedgerLoad(string name, Dictionary<string, JObject> into, ref string loadedFrom)
        {
            string path = System.IO.Path.Combine(GamePaths.DataPath, "claudebots", name);
            if (loadedFrom == path) return;
            into.Clear();
            loadedFrom = path;
            try
            {
                if (System.IO.File.Exists(path))
                    foreach (var kv in JObject.Parse(System.IO.File.ReadAllText(path)))
                        if (kv.Value is JObject row) into[kv.Key] = row;
            }
            catch (Exception) { }
        }

        static void LedgerSave(string path, Dictionary<string, JObject> rows)
        {
            var all = new JObject();
            foreach (var kv in rows) all[kv.Key] = kv.Value;
            try
            {
                System.IO.File.WriteAllText(path + ".tmp", all.ToString(Newtonsoft.Json.Formatting.None));
                System.IO.File.Move(path + ".tmp", path, true);
            }
            catch (Exception) { }
        }

        static void PitsLoad() => LedgerLoad("pittraps.json", pitTraps, ref pitTrapsPath);
        static void NestsLoad() => LedgerLoad("nests.json", nests, ref nestsPath);
        static string PosKey(BlockPos p) => p.X + "," + p.Y + "," + p.Z;

        static BlockPos KeyPos(string k)
        {
            string[] xyz = k.Split(',');
            int x, y, z;
            return xyz.Length == 3 && int.TryParse(xyz[0], out x) && int.TryParse(xyz[1], out y) && int.TryParse(xyz[2], out z)
                ? new BlockPos(x, y, z, 0) : null;
        }

        /// <summary>The floor cells of a pit (where creatures stand, the trough among them).</summary>
        static List<BlockPos> PitCells(JObject row)
        {
            var list = new List<BlockPos>();
            if (row["cells"] is JArray cells)
                foreach (JToken c in cells)
                    if (c is JArray a && a.Count >= 3) list.Add(new BlockPos((int)a[0], (int)a[1], (int)a[2], 0));
            return list;
        }

        /// <summary>The depth of the pit trap whose floor holds the cell (its floor cells out), 0 and null: no pit.</summary>
        int PitDepthAt(BlockPos cell, out List<BlockPos> floor)
        {
            floor = null;
            PitsLoad();
            foreach (var kv in pitTraps)
            {
                List<BlockPos> f = PitCells(kv.Value);
                foreach (BlockPos p in f)
                {
                    if (!p.Equals(cell)) continue;
                    floor = f;
                    return (int?)kv.Value["depth"] ?? 2;
                }
            }
            return 0;
        }

        /// <summary>The cell is down in the pit (over its floor, under its rim).</summary>
        static bool InPit(BlockPos c, List<BlockPos> floor, int depth)
        {
            foreach (BlockPos f in floor) if (f.X == c.X && f.Z == c.Z && c.Y >= f.Y && c.Y < f.Y + depth) return true;
            return false;
        }

        /// <summary>The body's feet are down in a pit trap (03.11 stand: a walk round the pit's edge to feed it slipped the bot
        /// in, and InHole did not see a hole there — Pits.cs takes it for one).</summary>
        bool InPitTrap(BlockPos feet)
        {
            PitsLoad();
            foreach (var kv in pitTraps)
            {
                List<BlockPos> f = PitCells(kv.Value);
                if (InPit(feet, f, (int?)kv.Value["depth"] ?? 2)) return true;
            }
            return false;
        }

        /// <summary>After climbing out of a pit trap on blocks from the bag (Pits.cs ClimbOut): onto its rim and those blocks
        /// dug back from there, the top first, and what falls in taken from the rim — as a player does (03.11 stand: `steps
        /// clean` took the column from under the bot's own feet and it fell back in).</summary>
        IEnumerable<object> PitStepsBack(BlockPos was)
        {
            PitsLoad();
            List<BlockPos> floor = null;
            int depth = 2;
            foreach (var kv in pitTraps)
            {
                List<BlockPos> f = PitCells(kv.Value);
                int dp = (int?)kv.Value["depth"] ?? 2;
                if (InPit(was, f, dp)) { floor = f; depth = dp; break; }
            }
            if (floor == null) yield break;
            List<BlockPos> rim = PitRimOf(floor[0]);
            if (rim == null || rim.Count == 0) yield break;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var steps = new List<BlockPos>();
            for (int dy = depth - 1; dy >= 0; dy--)
                foreach (BlockPos f in floor)
                {
                    var c = f.AddCopy(0, dy, 0);
                    Block b = ba.GetBlock(c, BlockLayersAccess.Solid);
                    if (!(b is BlockTroughBase) && !(b is BlockHenbox) && !Free(c)) steps.Add(c);
                }
            var before = LyingAround(MidOf(floor[0]), 6);
            int back = 0;
            foreach (BlockPos c in steps)
            {
                var ok = new bool[1];
                foreach (object s in StandOnRimFor(c, rim, ok)) yield return s;
                if (!ok[0]) break;
                var outcome = new string[3];
                foreach (object s in DigBlock(c, outcome, null, false, BreakWhy.Own)) yield return s;
                if (outcome[0] != null || outcome[1] != null) break;
                back++;
            }
            foreach (EntityItem ei in GroundItems(MidOf(floor[0]), 3, Matcher("all")))
            {
                if (before.Contains(ei.EntityId) || EyeAt(bot.ServerPos.XYZ).DistanceTo(ei.ServerPos.XYZ) > Reach) continue;
                ItemStack left = PutInBag(ei.Itemstack);
                if (left == null) ei.Die(EnumDespawnReason.PickedUp);
                else ei.Itemstack = left;
            }
            Progress("out of the pit trap: " + back + " of my " + steps.Count + " block(s) in it dug back from the rim"
                + (back < steps.Count ? " — the rest is a way out for the animals" : ""));
        }

        /// <summary>The rim of the pit trap a creature (or its carcass) is down in, nearest stand to the bot first; null: it is
        /// in none. Such a one is struck and butchered from the rim (Hunting.cs), never from down in the pit.</summary>
        List<BlockPos> PreyPitRim(Entity e)
        {
            if (e == null) return null;
            var c = new BlockPos((int)Math.Floor(e.ServerPos.X), (int)Math.Floor(e.ServerPos.Y + 0.01), (int)Math.Floor(e.ServerPos.Z), 0);
            PitsLoad();
            foreach (var kv in pitTraps)
            {
                List<BlockPos> f = PitCells(kv.Value);
                if (InPit(c, f, (int?)kv.Value["depth"] ?? 2)) return PitRimOf(f[0]);
            }
            return null;
        }

        /// <summary>
        /// Down in a pit trap that holds it: the pit deeper than the creature climbs (Beasts.cs Step). A sheep (2.1) in a pit
        /// two deep is not held — it walks out, and reaches whoever stands on the rim (e186 17.11 «Проба»: the ewe in the hens'
        /// pit struck Евдокия on its rim and walked out; on the stand 20.11 the same, then it came up out of the pit by itself).
        /// Such a one is still struck from the rim, never from down in the pit, but it is no caught game.
        /// </summary>
        bool PitHolds(Entity e)
        {
            if (e == null || PreyPitRim(e) == null) return false;
            var c = new BlockPos((int)Math.Floor(e.ServerPos.X), (int)Math.Floor(e.ServerPos.Y + 0.01), (int)Math.Floor(e.ServerPos.Z), 0);
            foreach (var kv in pitTraps)
            {
                int depth = (int?)kv.Value["depth"] ?? 2;
                if (InPit(c, PitCells(kv.Value), depth)) return !e.Alive || (TemperOf(e)?.Step ?? 1.1f) < depth;
            }
            return false;
        }

        /// <summary>Where the bot's blow at a creature down in a pit lands: its back.</summary>
        static Vec3d PreyAim(Entity e) => e.ServerPos.XYZ.AddCopy(0, Math.Max(0.2, (e.CollisionBox?.Y2 ?? 0.6f) * 0.8), 0);

        /// <summary>From where the body stands on the rim the creature in the pit is within a blow's reach.</summary>
        bool StrikesDown(Entity e, List<BlockPos> rim) => RimHere(rim) && EyeAt(bot.ServerPos.XYZ).DistanceTo(PreyAim(e)) <= Reach - 0.3;

        /// <summary>To the place on the pit's rim nearest the creature in it, from which it is within a blow's reach (it moves
        /// about the pit: looked at again on each blow).</summary>
        IEnumerable<object> RimToStrike(Entity e, List<BlockPos> rim, bool[] ok)
        {
            ok[0] = StrikesDown(e, rim);
            if (ok[0]) yield break;
            Vec3d aim = PreyAim(e);
            var stands = new List<BlockPos>(rim);
            stands.Sort((a, b) => EyeAt(new Vec3d(a.X + 0.5, a.Y, a.Z + 0.5)).DistanceTo(aim).CompareTo(EyeAt(new Vec3d(b.X + 0.5, b.Y, b.Z + 0.5)).DistanceTo(aim)));
            foreach (BlockPos st in stands)
            {
                if (EyeAt(new Vec3d(st.X + 0.5, st.Y, st.Z + 0.5)).DistanceTo(aim) > Reach - 0.3) break;
                string fail = null;
                IEnumerator<object> walk = WalkTo(new Vec3d(st.X + 0.5, st.Y, st.Z + 0.5), 0.45, 15).GetEnumerator();
                while (true)
                {
                    try { if (!walk.MoveNext()) break; }
                    catch (TaskFail f) { fail = f.Message; break; }
                    yield return walk.Current;
                }
                if (fail == null && StrikesDown(e, rim)) { ok[0] = true; yield break; }
            }
        }

        /// <summary>A cell of the pit's wall (round its floor, up to its rim) that does not hold a creature in, or null.</summary>
        string PitWallOpen(List<BlockPos> floor, int depth)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var inside = new HashSet<long>();
            foreach (BlockPos f in floor) inside.Add(Key(new BlockPos(f.X, 0, f.Z, 0)));
            foreach (BlockPos f in floor)
                foreach (BlockFacing side in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = f.AddCopy(side);
                    if (inside.Contains(Key(new BlockPos(n.X, 0, n.Z, 0)))) continue;
                    for (int dy = 0; dy < depth; dy++)
                    {
                        BlockPos c = n.AddCopy(0, dy, 0);
                        if (!PitWall(ba.GetBlock(c, BlockLayersAccess.Solid))) return P(c);
                    }
                }
            return null;
        }

        /// <summary>Down in a pit trap on its trough or hen box: a step onto a free cell of its floor (a block goes under the
        /// feet there, not into the wall).</summary>
        IEnumerable<object> OffPitFurniture(BlockPos feet)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (Free(feet) && ba.GetBlock(feet, BlockLayersAccess.Solid).Id == 0) yield break;
            PitsLoad();
            foreach (var kv in pitTraps)
            {
                List<BlockPos> floor = PitCells(kv.Value);
                if (!InPit(feet, floor, (int?)kv.Value["depth"] ?? 2)) continue;
                foreach (BlockPos f in floor)
                {
                    if (ba.GetBlock(f, BlockLayersAccess.Solid).Id != 0 || !Free(f.UpCopy())) continue;
                    var ok = new bool[1];
                    foreach (object s in StepTo(new Vec3d(f.X + 0.5, f.Y, f.Z + 0.5), 0.3, 4, ok)) yield return s;
                    if (ok[0]) yield break;
                }
                yield break;
            }
        }

        /// <summary>The rim of the pit whose floor holds the cell, nearest stand first; null: no pit there.</summary>
        List<BlockPos> PitRimOf(BlockPos cell)
        {
            List<BlockPos> floor;
            int depth = PitDepthAt(cell, out floor);
            if (floor == null) return null;
            int x0 = int.MaxValue, z0 = int.MaxValue, x1 = int.MinValue, z1 = int.MinValue;
            foreach (BlockPos f in floor) { x0 = Math.Min(x0, f.X); z0 = Math.Min(z0, f.Z); x1 = Math.Max(x1, f.X); z1 = Math.Max(z1, f.Z); }
            return RimStands(x0, z0, floor[0].Y + depth - 1, x1 - x0 + 1, z1 - z0 + 1);
        }

        // ---- the place ----

        /// <summary>Ground a pit is dug in by hand or shovel, whose walls stand: soil, forest floor, clay, peat — not gravel
        /// or sand (they slide in sideways, game-facts), not rock.</summary>
        static bool PitGround(Block b)
        {
            string p = b?.Code?.Path ?? "";
            return p.StartsWith("soil-") || p.StartsWith("forestfloor") || p.StartsWith("rawclay-") || p.StartsWith("peat-");
        }

        /// <summary>A wall that keeps a creature in: a full block that does not slide.</summary>
        static bool PitWall(Block b) => FullCube(b) && !Loose(b) && !b.IsLiquid();

        /// <summary>Why a pit of w × d with its corner at x0,z0, its ground's top at g, will not do; null when it will.</summary>
        string PitSiteWrong(int x0, int z0, int g, int w, int d, int depth, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int x = x0 - 1; x <= x0 + w; x++)
                for (int z = z0 - 1; z <= z0 + d; z++)
                {
                    bool inside = x >= x0 && x < x0 + w && z >= z0 && z < z0 + d;
                    for (int y = g - depth; y <= g + 2; y++)
                        if (ba.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Fluid).Id != 0) return "water by it";
                    if (!inside)
                    {
                        for (int y = g - depth + 1; y <= g; y++)
                            if (!PitWall(ba.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Solid))) return "its wall at " + x + " " + y + " " + z + " would not hold";
                        continue;
                    }
                    for (int y = g - depth + 1; y <= g; y++)
                        if (!PitGround(ba.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Solid))) return "not soil to dig at " + x + " " + y + " " + z;
                    var floor = new BlockPos(x, g - depth, z, 0);
                    if (!PitWall(ba.GetBlock(floor, BlockLayersAccess.Solid))) return "no firm floor under it";
                    for (int y = g + 1; y <= g + 2; y++)
                    {
                        Block over = ba.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Solid);
                        if (over.Id != 0 && (over.Replaceable < 6000 || over is BlockLeaves || IsTreeLog(over))) return "something stands on it";
                    }
                    var top = new BlockPos(x, g, z, 0);
                    if (WorkBlocked(top, forPlayer) != null) return WorkBlocked(top, forPlayer);
                    if (Occupied(top.UpCopy())) return "someone stands there";
                }
            PitsLoad();
            foreach (var kv in pitTraps)
            {
                BlockPos t = KeyPos(kv.Key);
                if (t != null && Math.Abs(t.X - (x0 + w / 2.0)) < 6 && Math.Abs(t.Z - (z0 + d / 2.0)) < 6 && Math.Abs(t.Y - g) < 8) return "another pit is by it";
            }
            return null;
        }

        /// <summary>The top of the ground in the column (a full block with air or plants over it), within ±4 of y; int.MinValue: none.</summary>
        int GroundTop(int x, int y, int z)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int dy = 4; dy >= -4; dy--)
            {
                var p = new BlockPos(x, y + dy, z, 0);
                if (!FullCube(ba.GetBlock(p, BlockLayersAccess.Solid))) continue;
                Block over = ba.GetBlock(p.UpCopy(), BlockLayersAccess.Solid);
                if (over.Id == 0 || over.Replaceable >= 6000) return y + dy;
            }
            return int.MinValue;
        }

        /// <summary>Cells on the rim of the pit a body stands in (feet at g + 1), nearest to the bot first.</summary>
        List<BlockPos> RimStands(int x0, int z0, int g, int w, int d)
        {
            var list = new List<BlockPos>();
            for (int x = x0 - 1; x <= x0 + w; x++)
                for (int z = z0 - 1; z <= z0 + d; z++)
                {
                    bool inside = x >= x0 && x < x0 + w && z >= z0 && z < z0 + d;
                    bool side = (x == x0 - 1 || x == x0 + w) != (z == z0 - 1 || z == z0 + d);      // beside an edge, not a corner
                    if (inside || !side) continue;
                    var feet = new BlockPos(x, g + 1, z, 0);
                    if (Standable(feet)) list.Add(feet);       // (a floor under it: not over a hole in the rim)
                }
            Vec3d me = bot.ServerPos.XYZ;
            list.Sort((a, b) => MidOf(a).DistanceTo(me).CompareTo(MidOf(b).DistanceTo(me)));
            return list;
        }

        /// <summary>To a rim cell from which the cell is hit (in reach and sight), trying the rim round; false: none.</summary>
        IEnumerable<object> StandOnRimFor(BlockPos cell, List<BlockPos> rim, bool[] ok)
        {
            ok[0] = CanHit(cell) && RimHere(rim);
            if (ok[0]) yield break;
            foreach (BlockPos st in rim)
            {
                if (EyeAt(new Vec3d(st.X + 0.5, st.Y, st.Z + 0.5)).DistanceTo(MidOf(cell)) > Reach - 0.2) continue;
                string fail = null;
                IEnumerator<object> walk = WalkTo(new Vec3d(st.X + 0.5, st.Y, st.Z + 0.5), 0.45).GetEnumerator();
                while (true)
                {
                    try { if (!walk.MoveNext()) break; }
                    catch (TaskFail f) { fail = f.Message; break; }
                    yield return walk.Current;
                }
                if (fail == null && RimHere(rim) && CanHit(cell)) { ok[0] = true; yield break; }
            }
        }

        /// <summary>The body stands on the rim (not in the pit).</summary>
        bool RimHere(List<BlockPos> rim)
        {
            BlockPos feet = BodyFeet();
            foreach (BlockPos st in rim) if (st.X == feet.X && st.Z == feet.Z && Math.Abs(st.Y - feet.Y) <= 0) return true;
            return false;
        }

        // ---- pittrap ----

        IEnumerable<object> PitTrapSkill(JObject o)
        {
            if (o["put"] != null) { foreach (object s in PitPut(o)) yield return s; yield break; }
            // The game's small trough is not for pigs, sheep, goats (trough-small.json unsuitableFor), the large one not for
            // chickens and hares: trough=large|small chooses, else the small one if carried, else the large.
            string want = ((string)o["trough"] ?? "").ToLowerInvariant();
            System.Func<ItemStack, bool> small = st => st != null && st.Block is BlockTroughBase && st.Collectible.Code.Path.Contains("-small");
            System.Func<ItemStack, bool> large = st => st != null && st.Block is BlockTroughDoubleBlock;
            System.Func<ItemStack, bool> isTrough = want.StartsWith("l") ? large : want.StartsWith("s") ? small
                : BagFind(small) >= 0 ? small : large;
            if (BagFind(isTrough) < 0)
                throw new TaskFail("no " + (want.StartsWith("l") ? "large " : want.StartsWith("s") ? "small " : "") + "trough in my bag (small, for "
                    + "chickens and hares: craft trough-genericwood-small-ns, 4 planks; large, for pigs, sheep, goats: craft "
                    + "trough-genericwood-large-head-north, 5 planks) — the pit's bait goes in it");
            int depth = Math.Max(2, Math.Min(4, (int?)o["depth"] ?? 2));
            int size = Math.Max(1, Math.Min(2, (int?)o["size"] ?? 2));
            int w = 2, d = size;                                 // 2 × 1: a trough and a place by it; 2 × 2: room for a few
            string forPlayer = ForPlayer(o);
            Vec3d c = o["x"] != null || o["pos"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int r = Math.Max(1, Math.Min(PitSearchMax, (int?)o["r"] ?? 6));
            int cx = (int)Math.Floor(c.X), cy = (int)Math.Floor(c.Y), cz = (int)Math.Floor(c.Z);
            for (int i = 0; i < 40 && LoadArea(cx - r - 4, cz - r - 4, cx + r + 4, cz + r + 4) > 0; i++) yield return 0.25;
            if (o["x"] != null && o["y"] == null && o["pos"] == null)
            {
                int top = sapi.World.BlockAccessor.GetTerrainMapheightAt(new BlockPos(cx, 0, cz, 0));
                if (top > 0) cy = top + 1;
            }
            // The place: the nearest that will do, round the point (not the bot's own feet).
            int bx = 0, bz = 0, bg = 0;
            double best = double.MaxValue;
            string why = null;
            int looked = 0;
            for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                {
                    double dist = Sq(dx) + Sq(dz);
                    if (dist >= best) continue;
                    int x0 = cx + dx, z0 = cz + dz;
                    int g = GroundTop(x0, cy - 1, z0);
                    if (g == int.MinValue) continue;
                    bool level = true;
                    for (int x = x0; x < x0 + w && level; x++)
                        for (int z = z0; z < z0 + d && level; z++)
                            if (GroundTop(x, g, z) != g) level = false;
                    if (!level) continue;
                    looked++;
                    string wrong = PitSiteWrong(x0, z0, g, w, d, depth, forPlayer);
                    if (wrong == null && RimStands(x0, z0, g, w, d).Count == 0) wrong = "nowhere to stand by it";
                    if (wrong != null) { if (why == null) why = wrong; continue; }
                    best = dist;
                    bx = x0; bz = z0; bg = g;
                }
            if (best == double.MaxValue)
                throw new TaskFail("no place for a pit trap within " + r + " m of " + P(c) + " (" + looked + " level spots looked at"
                    + (why != null ? "; one of them: " + why : "") + ") — level soil, its walls firm (not gravel or sand), no water, nobody's claim");
            List<BlockPos> rim = RimStands(bx, bz, bg, w, d);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // The cells top down: plants off the top, then each layer, the farther cells of a layer first.
            var order = new List<BlockPos>();
            for (int y = bg + 1; y >= bg - depth + 1; y--)
            {
                var layer = new List<BlockPos>();
                for (int x = bx; x < bx + w; x++)
                    for (int z = bz; z < bz + d; z++)
                    {
                        var p = new BlockPos(x, y, z, 0);
                        if (ba.GetBlock(p, BlockLayersAccess.Solid).Id != 0) layer.Add(p);
                    }
                Vec3d near = MidOf(rim[0]);
                layer.Sort((a, b) => MidOf(b).DistanceTo(near).CompareTo(MidOf(a).DistanceTo(near)));
                order.AddRange(layer);
            }
            var before = LyingAround(new Vec3d(bx + w / 2.0, bg, bz + d / 2.0), 6);
            int dug = 0;
            foreach (BlockPos cell in order)
            {
                if (ba.GetBlock(cell, BlockLayersAccess.Solid).Id == 0) continue;
                var ok = new bool[1];
                foreach (object s in StandOnRimFor(cell, rim, ok)) yield return s;
                if (!ok[0]) throw new TaskFail("from the rim of the pit at " + bx + " " + bg + " " + bz + " I cannot reach " + P(cell) + " (dug " + dug + ")");
                var outcome = new string[3];
                foreach (object s in DigBlock(cell, outcome)) yield return s;
                if (outcome[1] != null) throw new TaskFail(outcome[1] + " (pit at " + bx + " " + bg + " " + bz + ", dug " + dug + ")");
                if (outcome[0] != null) throw new TaskFail(outcome[0] + " at " + P(cell) + " (dug " + dug + ")");
                if (!RimHere(rim)) throw new TaskFail("I slipped off the rim digging " + P(cell));
                dug++;
            }
            // What fell into the pit, reached from the rim and taken.
            int picked = 0;
            foreach (EntityItem ei in GroundItems(new Vec3d(bx + w / 2.0, bg - depth + 1, bz + d / 2.0), 3, Matcher("all")))
            {
                if (before.Contains(ei.EntityId) || EyeAt(bot.ServerPos.XYZ).DistanceTo(ei.ServerPos.XYZ) > Reach) continue;
                ItemStack left = PutInBag(ei.Itemstack);
                if (left == null) { ei.Die(EnumDespawnReason.PickedUp); picked++; }
                else ei.Itemstack = left;
            }
            // The trough on the floor, in the cell farthest from where the bot stands.
            var floor = new List<BlockPos>();
            for (int x = bx; x < bx + w; x++)
                for (int z = bz; z < bz + d; z++) floor.Add(new BlockPos(x, bg - depth + 1, z, 0));
            foreach (BlockPos f in floor)
                if (!Free(f) || !Free(f.UpCopy())) throw new TaskFail("the pit at " + P(f) + " is not open after digging");
            Vec3d me = bot.ServerPos.XYZ;
            floor.Sort((a, b) => MidOf(b).DistanceTo(me).CompareTo(MidOf(a).DistanceTo(me)));
            BlockPos tp = floor[0];
            FaceTowards(MidOf(tp));
            PlayAnim("interactstatic");
            yield return 0.6;
            StopAnim("interactstatic");
            int ti = BagFind(isTrough);
            if (ti < 0) throw new TaskFail("the trough is gone from my bag (the pit is dug at " + bx + " " + bg + " " + bz + ")");
            Block trough = bag[ti].Itemstack.Block;
            if (trough is BlockTroughDoubleBlock dbl)
            {
                // Two cells along a side of the floor, both far from the rim the bot stands on: the feet in the farthest, the
                // head beside it (the block entity is the head's), each turned to the other as the game places them
                // (BlockTroughDoubleBlock.TryPlaceBlock: head at feet + dir, side = dir.Opposite).
                BlockPos feetAt = tp, headAt = null;
                for (int i = 1; i < floor.Count && headAt == null; i++)
                    if (Math.Abs(floor[i].X - tp.X) + Math.Abs(floor[i].Z - tp.Z) == 1) headAt = floor[i];
                if (headAt == null) throw new TaskFail("a large trough takes two cells side by side: dig size=2");
                BlockFacing dir = headAt.X > feetAt.X ? BlockFacing.EAST : headAt.X < feetAt.X ? BlockFacing.WEST
                    : headAt.Z > feetAt.Z ? BlockFacing.SOUTH : BlockFacing.NORTH;
                string side = dir.Opposite.Code;
                Block head = sapi.World.GetBlock(dbl.CodeWithVariants(new[] { "part", "side" }, new[] { "large-head", side }));
                Block feet = sapi.World.GetBlock(dbl.CodeWithVariants(new[] { "part", "side" }, new[] { "large-feet", side }));
                if (head == null || feet == null) throw new TaskFail("no large trough turned " + side + " in this game");
                ba.SetBlock(head.BlockId, headAt);
                ba.SetBlock(feet.BlockId, feetAt);
                tp = headAt;
                trough = head;
            }
            else ba.SetBlock(trough.BlockId, tp);
            if (!(ba.GetBlockEntity(tp) is BlockEntityTrough))
            {
                ba.SetBlock(0, tp);
                throw new TaskFail("the trough would not stand at " + P(tp));
            }
            bag[ti].TakeOut(1);
            bag[ti].MarkDirty();
            SaveBag();
            sapi.World.PlaySoundAt(new AssetLocation("game:sounds/block/planks"), tp, -0.5, null);
            var cells = new JArray();
            foreach (BlockPos f in floor) cells.Add(new JArray(f.X, f.Y, f.Z));
            PitsLoad();
            pitTraps[PosKey(tp)] = new JObject { ["bot"] = def.Id, ["cells"] = cells, ["depth"] = depth, ["top"] = bg, ["t"] = Now() };
            LedgerSave(pitTrapsPath, pitTraps);
            job.Status = "dug a pit trap " + w + "x" + d + ", " + depth + " deep, at " + bx + " " + bg + " " + bz + " (floor y " + (bg - depth + 1) + "), "
                + trough.Code.Path + " at " + tp.X + " " + tp.Y + " " + tp.Z + " in it; " + dug + " blocks dug, " + picked + " picked up out of it. "
                + "Bait the trough: feed x=" + tp.X + " y=" + tp.Y + " z=" + tp.Z + " what=grain- (chickens; pigs in a large trough; hares: vegetable-). "
                + "A creature after the food drops in and cannot climb out (pigs, chickens, hares: 2 deep; sheep 3; goats 4); check with pittraps. "
                + CarriedText();
        }

        /// <summary>pittrap pos=<trough> put=henbox: a block from the bag set on a free cell of the pit's floor, from the rim.</summary>
        IEnumerable<object> PitPut(JObject o)
        {
            PitsLoad();
            Vec3d at = TargetOf(o);
            string key = null;
            JObject row = null;
            double best = 4;
            foreach (var kv in pitTraps)
            {
                BlockPos t = KeyPos(kv.Key);
                if (t == null || MidOf(t).DistanceTo(at) >= best) continue;
                best = MidOf(t).DistanceTo(at);
                key = kv.Key;
                row = kv.Value;
            }
            if (row == null) throw new TaskFail("no pit trap at " + P(at) + " (pittraps lists them)");
            string what = (string)o["put"];
            System.Func<ItemStack, bool> named = Matcher(what);
            int bi = BagFind(st => st != null && st.Block != null && named(st));
            if (bi < 0) throw new TaskFail("no " + what + " in my bag to put in the pit");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos trough = KeyPos(key);
            BlockPos cell = null;
            foreach (BlockPos f in PitCells(row))
            {
                if (f.Equals(trough) || !Free(f) || ba.GetBlock(f, BlockLayersAccess.Solid).Id != 0) continue;
                bool someone = false;
                foreach (Entity e in sapi.World.GetEntitiesAround(MidOf(f), 1.2f, 1.5f, en => en.Alive && en is EntityAgent))
                    if (InCell(e.ServerPos.XYZ, f)) someone = true;
                if (!someone) { cell = f; break; }
            }
            if (cell == null) throw new TaskFail("no free cell on the floor of the pit at " + key + " (taken, or a creature stands on it)");
            int depth = (int?)row["depth"] ?? 2;
            List<BlockPos> rim = PitRimOf(cell);
            if (rim == null || rim.Count == 0) throw new TaskFail("nowhere to stand on the rim of the pit at " + key);
            var ok = new bool[1];
            foreach (object s in StandOnRimFor(cell, rim, ok)) yield return s;
            if (!ok[0]) throw new TaskFail("from the rim I cannot reach the floor of the pit at " + P(cell));
            FaceTowards(MidOf(cell));
            PlayAnim("interactstatic");
            yield return 0.6;
            StopAnim("interactstatic");
            bi = BagFind(st => st != null && st.Block != null && named(st));
            if (bi < 0) throw new TaskFail("the " + what + " is gone from my bag");
            Block b = bag[bi].Itemstack.Block;
            ba.SetBlock(b.BlockId, cell);
            bag[bi].TakeOut(1);
            bag[bi].MarkDirty();
            SaveBag();
            if (b is BlockHenbox) NestKept(cell);
            job.Status = "put " + b.Code.Path + " at " + P(cell) + " on the floor of the pit at " + key.Replace(',', ' ') + " (" + depth + " deep). " + CarriedText();
        }

        // ---- pittraps ----

        IEnumerable<object> PitTrapsSkill(JObject o)
        {
            PitsLoad();
            bool any = (bool?)o["any"] ?? false;
            int r = Math.Max(8, Math.Min(256, (int?)o["r"] ?? 96));
            Vec3d me = bot.ServerPos.XYZ;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var lines = new List<string>();
            var gone = new List<string>();
            foreach (var kv in pitTraps)
            {
                BlockPos t = KeyPos(kv.Key);
                if (t == null) continue;
                int who = (int?)kv.Value["bot"] ?? 0;
                if ((!any && who != def.Id) || MidOf(t).DistanceTo(me) > r) continue;
                if (sapi.World.BlockAccessor.GetChunkAtBlockPos(t) == null) { lines.Add(t.X + " " + t.Y + " " + t.Z + ": not loaded"); continue; }
                List<BlockPos> floor = PitCells(kv.Value);
                int open = 0;
                foreach (BlockPos f in floor) if (Free(f.UpCopy())) open++;
                var be = ba.GetBlockEntity(t) as BlockEntityTrough;
                if (be == null && open == 0) { gone.Add(kv.Key); continue; }          // filled in: no pit any more
                string trough;
                if (be == null) trough = "no trough in it";
                else if (be.Inventory[0].Empty) trough = "trough empty";
                else
                {
                    ContentConfig cfg = ItemSlotTrough.getContentConfig(sapi.World, be.contentConfigs, be.Inventory[0]);
                    int q = Math.Max(1, cfg == null ? 1 : cfg.QuantityPerFillLevel);
                    trough = "trough " + CodeOf(be.Inventory[0]) + " " + be.Inventory[0].StackSize / q + "/" + (cfg == null ? 8 : cfg.MaxFillLevels);
                }
                var inIt = new List<string>();
                var nestsIn = new List<string>();
                int depthHere = (int?)kv.Value["depth"] ?? 2, filled = 0;
                foreach (BlockPos f in floor)
                {
                    if (ba.GetBlock(f) is BlockHenbox && ba.GetBlockEntity(f) is BlockEntityHenBox hb) nestsIn.Add("hen box at " + P(f) + " with " + hb.CountEggs() + " eggs");
                    for (int dy = 0; dy < depthHere; dy++)
                    {
                        Block b = ba.GetBlock(f.AddCopy(0, dy, 0), BlockLayersAccess.Solid);
                        if (!(b is BlockTroughBase) && !(b is BlockHenbox) && !Free(f.AddCopy(0, dy, 0))) filled++;     // (a skeleton, an egg: no step)
                    }
                }
                if (filled > 0) nestsIn.Add(filled + " block(s) in it — a step out for them (dig them from the rim)");
                string wallOpen = PitWallOpen(floor, depthHere);
                if (wallOpen != null) nestsIn.Add("its wall is open at " + wallOpen + " — a way out for them (a block there)");
                Vec3d mid = new Vec3d(0, 0, 0);
                foreach (BlockPos f in floor) mid.Add(f.X + 0.5, f.Y, f.Z + 0.5);
                mid.Mul(1.0 / Math.Max(1, floor.Count));
                foreach (Entity e in sapi.World.GetEntitiesAround(mid, 3, 2, en => en.Alive && en is EntityAgent && !(en is EntityPlayer) && !(en is EntityPlayerBot)))
                {
                    bool inside = false;
                    foreach (BlockPos f in floor) if (InCell(e.ServerPos.XYZ, f)) inside = true;
                    if (!inside) continue;
                    inIt.Add("#" + e.EntityId + " " + e.Code.Path + " (generation " + e.WatchedAttributes.GetInt("generation", 0) + ")");
                }
                lines.Add(t.X + " " + t.Y + " " + t.Z + " (" + ((int?)kv.Value["depth"] ?? 2) + " deep, " + floor.Count + " cells, by " + NameOf(who) + "): " + trough
                    + (nestsIn.Count > 0 ? "; " + string.Join(", ", nestsIn.ToArray()) : "")
                    + "; in it: " + (inIt.Count > 0 ? string.Join(", ", inIt.ToArray()) : "nobody"));
            }
            if (gone.Count > 0)
            {
                foreach (string k in gone) pitTraps.Remove(k);
                LedgerSave(pitTrapsPath, pitTraps);
            }
            if (lines.Count == 0) throw new TaskFail("no pit traps of " + (any ? "anyone's" : "mine") + " within " + r + " m (pittrap digs one)");
            job.Status = "pit traps: " + string.Join(" | ", lines.ToArray());
            yield break;
        }

        string NameOf(int id)
        {
            if (id == def.Id) return "me";
            foreach (ClaudeBotSystem b in mgr.Bots) if (b.Def.Id == id) return b.Def.Name;
            return "#" + id;
        }

        // ---- eggs ----

        void NestKept(BlockPos p)
        {
            NestsLoad();
            nests[PosKey(p)] = new JObject { ["bot"] = def.Id, ["t"] = Now() };
            LedgerSave(nestsPath, nests);
        }

        static bool GroundEgg(Block b) => b?.Code != null && b.Code.Path.StartsWith("egg-") && !b.Code.Path.EndsWith("-broken");

        IEnumerable<object> EggsSkill(JObject o)
        {
            bool all = (bool?)o["all"] ?? false;
            int r = Math.Max(4, Math.Min(32, (int?)o["r"] ?? 16));
            Vec3d c = o["x"] != null || o["pos"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            List<BlockPos> found = FindBlocks(c, r, 6, b => b is BlockHenbox || GroundEgg(b), 64);
            if (found.Count == 0) throw new TaskFail("no hen box and no eggs on the ground within " + r + " m of " + P(c) + " (henbox: 5 planks and dry grass; a hen lays in one within 42 m)");
            Vec3d me = bot.ServerPos.XYZ;
            found.Sort((a, b) => MidOf(a).DistanceTo(me).CompareTo(MidOf(b).DistanceTo(me)));
            int took = 0, left = 0, boxes = 0, ground = 0;
            var skipped = new List<string>();
            foreach (BlockPos p in found)
            {
                Block b = ba.GetBlock(p);
                bool box = b is BlockHenbox;
                var hb = box ? ba.GetBlockEntity(p) as BlockEntityHenBox : null;
                if (box && (hb == null || hb.CountEggs() == 0)) { if (hb != null) { boxes++; NestKept(p); } continue; }
                if (!box && !GroundEgg(b)) continue;
                string fail = null;
                List<BlockPos> rim = PitRimOf(p);
                if (rim != null)
                {
                    // In a pit trap: from its rim, never down in it.
                    var onRim = new bool[1];
                    foreach (object s in StandOnRimFor(p, rim, onRim)) yield return s;
                    if (!onRim[0]) fail = "no place on the pit's rim reaches it";
                }
                else
                {
                    IEnumerator<object> walk = ReachFor(p).GetEnumerator();
                    while (true)
                    {
                        try { if (!walk.MoveNext()) break; }
                        catch (TaskFail f) { fail = f.Message; break; }
                        yield return walk.Current;
                    }
                }
                if (fail != null || EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(p)) > Reach || !InSight(p))
                {
                    skipped.Add(P(p) + ": out of reach" + (fail != null ? " (" + fail + ")" : ""));
                    continue;
                }
                if (WorkBlocked(p, ForPlayer(o)) != null) { skipped.Add(P(p) + ": " + WorkBlocked(p, ForPlayer(o))); continue; }
                FaceTowards(MidOf(p));
                PlayAnim("interactstatic");
                yield return 0.5;
                StopAnim("interactstatic");
                if (box)
                {
                    hb = ba.GetBlockEntity(p) as BlockEntityHenBox;
                    if (hb == null) continue;
                    boxes++;
                    NestKept(p);
                    int flock = 0;
                    foreach (Entity e in sapi.World.GetEntitiesAround(MidOf(p), 12, 4, en => en.Alive && en.Code.Path.StartsWith("chicken-"))) flock++;
                    for (int i = 0; i < hb.Inventory.Count; i++)
                    {
                        ItemSlot s = hb.Inventory[i];
                        if (s.Empty) continue;
                        bool fertile = s.Itemstack.Attributes["chick"] != null;
                        if (fertile && !all && flock < FlockWant) { left++; continue; }
                        ItemStack egg = s.TakeOutWhole();
                        int n = egg.StackSize;
                        ItemStack rest = PutInBag(egg);
                        if (rest != null) { s.Itemstack = rest; n -= rest.StackSize; }
                        took += n;
                        hb.Inventory.DidModifyItemSlot(s);
                        if (rest != null) break;
                    }
                    hb.MarkDirty(true);
                }
                else
                {
                    if (!GroundEgg(ba.GetBlock(p))) continue;
                    ItemStack[] drops = ba.GetBlock(p).GetDrops(sapi.World, p, null);
                    ba.SetBlock(0, p);
                    ground++;
                    if (drops != null)
                        foreach (ItemStack st in drops)
                        {
                            if (st == null) continue;
                            int n = st.StackSize;
                            ItemStack rest = PutInBag(st);
                            if (rest != null) { sapi.World.SpawnItemEntity(rest, MidOf(p)); n -= rest.StackSize; }
                            took += n;
                        }
                }
                sapi.World.PlaySoundAt(new AssetLocation("game:sounds/player/collect"), p, -0.5, null);
            }
            SaveBag();
            if (took == 0)
            {
                throw new TaskFail("no eggs taken: " + boxes + " hen box(es) looked into" + (left > 0 ? ", " + left + " fertile egg(s) left for chicks (the flock is under " + FlockWant + "; all=true takes them)" : ", empty")
                    + (skipped.Count > 0 ? "; " + string.Join("; ", skipped.ToArray()) : "") + " (a hen lays after eating 3 portions: grain in a trough near)");
            }
            job.Status = "took " + took + " eggs (" + boxes + " hen box(es)" + (ground > 0 ? ", " + ground + " nest(s) on the ground" : "") + ")"
                + (left > 0 ? ", left " + left + " fertile for chicks" : "") + (skipped.Count > 0 ? "; not reached: " + string.Join("; ", skipped.ToArray()) : "")
                + ". " + CarriedText();
        }

        // ---- creatures awake round the pits, traps and nests while a resident is about ----

        sealed class Awake
        {
            public Entity E;
            public EntityBehaviorControlledPhysics Physics;
            public float[] Acc = new float[1];
            public double Until;
        }

        static readonly Dictionary<long, Awake> awake = new Dictionary<long, Awake>();
        static long awakeListener = -1;
        static ICoreServerAPI awakeApi;

        /// <summary>Once a second (Manager.cs): the creatures round a resident's pit, basket trap or hen box kept thinking and
        /// moving for the next 3 s while a resident is within AwakeNear of it — as they would round a player at home.</summary>
        internal static void LivestockSecond(ICoreServerAPI api, ClaudeBotSystem[] bots)
        {
            if (awakeApi != api) { awake.Clear(); awakeListener = -1; awakeApi = api; }
            var bodies = new List<Vec3d>();
            foreach (ClaudeBotSystem b in bots)
                if (b.Body != null && b.Body.Alive) bodies.Add(b.Body.ServerPos.XYZ);
            if (bodies.Count == 0) return;
            var anchors = new List<Vec3d>();
            PitsLoad();
            NestsLoad();
            foreach (string k in pitTraps.Keys) { BlockPos p = KeyPos(k); if (p != null) anchors.Add(MidOf(p)); }
            foreach (string k in nests.Keys) { BlockPos p = KeyPos(k); if (p != null) anchors.Add(MidOf(p)); }
            foreach (ClaudeBotSystem b in bots)
                if (b.Body != null) foreach (BlockPos p in b.MyTraps()) anchors.Add(MidOf(p));
            double until = api.World.ElapsedMilliseconds / 1000.0 + 3;
            int count = 0;
            foreach (Vec3d a in anchors)
            {
                bool near = false;
                foreach (Vec3d body in bodies) if (Math.Abs(body.X - a.X) < AwakeNear && Math.Abs(body.Z - a.Z) < AwakeNear) { near = true; break; }
                if (!near || api.World.BlockAccessor.GetChunkAtBlockPos(new BlockPos((int)a.X, (int)a.Y, (int)a.Z, 0)) == null) continue;
                Entity[] round = api.World.GetEntitiesAround(a, (float)AwakeR, 8, e => e.Alive && e is EntityAgent && !(e is EntityPlayer) && !(e is EntityPlayerBot)
                    && e.Properties?.Attributes?["creatureDiet"]?.Exists == true);
                Array.Sort(round, (x, y) => x.ServerPos.SquareDistanceTo(a).CompareTo(y.ServerPos.SquareDistanceTo(a)));
                foreach (Entity e in round)
                {
                    if (count >= AwakeMost) break;
                    Awake w;
                    if (!awake.TryGetValue(e.EntityId, out w))
                    {
                        if (awake.Count >= AwakeMost) break;
                        awake[e.EntityId] = w = new Awake { E = e, Physics = e.GetBehavior<EntityBehaviorControlledPhysics>() };
                    }
                    w.Until = until;
                    count++;
                }
            }
            if (awake.Count > 0 && awakeListener < 0) awakeListener = api.Event.RegisterGameTickListener(AwakeTick, 20);
        }

        static void AwakeTick(float dt)
        {
            double now = awakeApi.World.ElapsedMilliseconds / 1000.0;
            List<long> done = null;
            foreach (var kv in awake)
            {
                Awake w = kv.Value;
                if (!w.E.Alive || w.Until < now)
                {
                    if (done == null) done = new List<long>();
                    done.Add(kv.Key);
                    if (w.E.Alive && w.E.IsTracked == 0) w.E.State = EnumEntityState.Inactive;
                    continue;
                }
                MoveCreature(w.E, w.Physics, w.Acc, dt);
            }
            if (done != null) foreach (long id in done) awake.Remove(id);
            if (awake.Count == 0 && awakeListener >= 0)
            {
                awakeApi.Event.UnregisterGameTickListener(awakeListener);
                awakeListener = -1;
            }
        }
    }
}
