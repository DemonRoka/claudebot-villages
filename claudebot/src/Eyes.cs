using System;
using System.Collections.Generic;
using System.Diagnostics;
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
    /// The eyes (20.10.2026, docs/soul.md §5): what is in plain sight from the bot's eye, by true lines of sight.
    ///
    /// A line of sight (SightClear) walks the cells between the eye and the point looked at (a voxel walk, every cell
    /// once). It is stopped by an opaque block (a full cube: stone, soil, logs, planks, a chest-sized block), by the boxes
    /// of a partial block crossing it (slabs, stairs, a shut door, fences' posts and rails, carved blocks), by the third
    /// cell of leaves (two may be seen through: a sparse crown, a hedge's edge — three are a crown or a thicket), and by land
    /// that is not loaded. Air, water, glass, plants, grass and torches are looked through. The cell of the thing looked
    /// at itself does not count.
    ///
    /// sight[] (LookAbout, every ~5 s for a soul): up to 24 notable things in plain sight, the most interesting first, then
    /// the nearest: players (with what they hold), bots, traders, hostile creatures, fire (a wildfire, a lit firepit, forge,
    /// kiln, oven, charcoal pit), animals, things on the ground (24 m), ripe crops, ripe fruit trees, berry bushes, mushrooms,
    /// bits of ore on the ground, ruins and old settlements, water (one entry a lake or a stream: its nearest seen point),
    /// house doors, chests and devices. Blocks up to 48 m, creatures and people 64 m. Things of a kind close together are one
    /// entry with n (a flock, a bed of cabbages, a patch of mushrooms).
    ///
    /// Cost, by design (the senses order shows the real one): the ground is read in the columns round the eye — every
    /// column within 16 m, every other one (in turn) beyond to 48 m, 3–4 cells a column (the top by the rain map, what lies
    /// on it, what lies on the bare ground under a crown or a roof): ~2,500 columns, ~8,000 cells; block entities from the
    /// chunks' own lists (no cells read); creatures by the game's query round a point. Rays only for the best candidates,
    /// in order, until 24 are seen: at most 150 rays of at most ~110 cells. A few milliseconds a bot every 5 s, the bots in
    /// turn. Nothing is loaded for a look.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int SightMax = 24, SightBlocksR = 48, SightEntitiesR = 64, SightItemsR = 24, SightRuinsR = 64;
        const int SightNearAll = 16;            // every ground column within this; every other one beyond
        const int SightRays = 150;
        const int LeavesStop = 3;               // the cell of leaves that stops a line of sight

        // What a block does to a line of sight, by block id: -1 not yet known, 0 clear, 1 leaves, 2 opaque, 3 by its boxes.
        static sbyte[] sightClass;
        readonly BlockPos sightPos = new BlockPos(0, 0, 0, 0);
        int rayCells;                           // cells walked by the rays of the last look (for the cost)

        sbyte SightClassOf(Block b)
        {
            if (b == null || b.Id == 0) return 0;
            int id = b.BlockId;
            if (id < 0) return 0;
            if (sightClass == null || id >= sightClass.Length)
            {
                var n = new sbyte[Math.Max(Math.Max(sapi.World.Blocks.Count, id + 1), sightClass == null ? 0 : sightClass.Length)];
                for (int i = 0; i < n.Length; i++) n[i] = sightClass != null && i < sightClass.Length ? sightClass[i] : (sbyte)-1;
                sightClass = n;
            }
            sbyte c = sightClass[id];
            if (c >= 0) return c;
            c = SightClassNew(b);
            sightClass[id] = c;
            return c;
        }

        static sbyte SightClassNew(Block b)
        {
            if (b.IsLiquid()) return 0;
            EnumBlockMaterial m = b.BlockMaterial;
            if (m == EnumBlockMaterial.Glass) return 0;
            if (m == EnumBlockMaterial.Leaves) return 1;
            // Boxes that change with the block's state or carving: looked at each time.
            if (b is BlockMicroBlock || b is BlockBaseDoor || b.HasBehavior<BlockBehaviorDoor>()) return 3;
            Cuboidf[] boxes = b.CollisionBoxes;
            if (boxes == null || boxes.Length == 0) return 0;      // grass, flowers, torches: looked through
            if (FullCube(b)) return 2;
            if (m == EnumBlockMaterial.Plant) return 0;             // bushes, reeds
            return 3;
        }

        /// <summary>
        /// Whether nothing stops the eye's line from `from` to `to` (see the class's summary): the cells between them are
        /// walked, the one `to` lies in is not looked at.
        /// </summary>
        bool SightClear(Vec3d from, Vec3d to)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            double dx = to.X - from.X, dy = to.Y - from.Y, dz = to.Z - from.Z;
            int x = (int)Math.Floor(from.X), y = (int)Math.Floor(from.Y), z = (int)Math.Floor(from.Z);
            int tx = (int)Math.Floor(to.X), ty = (int)Math.Floor(to.Y), tz = (int)Math.Floor(to.Z);
            int sx = Math.Sign(dx), sy = Math.Sign(dy), sz = Math.Sign(dz);
            double tMaxX = sx != 0 ? (sx > 0 ? x + 1 - from.X : from.X - x) / Math.Abs(dx) : double.MaxValue;
            double tMaxY = sy != 0 ? (sy > 0 ? y + 1 - from.Y : from.Y - y) / Math.Abs(dy) : double.MaxValue;
            double tMaxZ = sz != 0 ? (sz > 0 ? z + 1 - from.Z : from.Z - z) / Math.Abs(dz) : double.MaxValue;
            double tdX = sx != 0 ? 1 / Math.Abs(dx) : double.MaxValue;
            double tdY = sy != 0 ? 1 / Math.Abs(dy) : double.MaxValue;
            double tdZ = sz != 0 ? 1 / Math.Abs(dz) : double.MaxValue;
            int mapY = sapi.WorldManager.MapSizeY;
            int lcx = int.MinValue, lcy = int.MinValue, lcz = int.MinValue;
            bool loaded = true;
            int leaves = 0, guard = 0;
            while (true)
            {
                if (x == tx && y == ty && z == tz) return true;
                if (tMaxX <= tMaxY && tMaxX <= tMaxZ)
                {
                    if (tMaxX > 1) return true;
                    x += sx;
                    tMaxX += tdX;
                }
                else if (tMaxY <= tMaxZ)
                {
                    if (tMaxY > 1) return true;
                    y += sy;
                    tMaxY += tdY;
                }
                else
                {
                    if (tMaxZ > 1) return true;
                    z += sz;
                    tMaxZ += tdZ;
                }
                if (x == tx && y == ty && z == tz) return true;
                if (++guard > 800) return false;
                rayCells++;
                if (y < 0) return false;
                if (y >= mapY) continue;                            // above the world: sky
                int cx = x >> 5, cy = y >> 5, cz = z >> 5;          // chunks of 32 (GlobalConstants.ChunkSize)
                if (cx != lcx || cy != lcy || cz != lcz)
                {
                    lcx = cx;
                    lcy = cy;
                    lcz = cz;
                    loaded = ba.GetChunk(cx, cy, cz) != null;
                }
                if (!loaded) return false;                          // land not loaded: not seen
                sightPos.Set(x, y, z);
                Block b = ba.GetBlock(sightPos, BlockLayersAccess.Solid);
                switch (SightClassOf(b))
                {
                    case 0:
                        continue;
                    case 1:
                        if (++leaves >= LeavesStop) return false;
                        continue;
                    case 2:
                        return false;
                    default:
                        Cuboidf[] boxes = null;
                        try { boxes = b.GetCollisionBoxes(ba, sightPos); }
                        catch (Exception) { }
                        if (SegmentHits(from, to, boxes, x, y, z)) return false;
                        continue;
                }
            }
        }

        /// <summary>Whether the segment from a to b crosses one of the boxes (block-relative) of the cell x,y,z.</summary>
        static bool SegmentHits(Vec3d a, Vec3d b, Cuboidf[] boxes, int x, int y, int z)
        {
            if (boxes == null) return false;
            double[] o = { a.X, a.Y, a.Z };
            double[] dir = { b.X - a.X, b.Y - a.Y, b.Z - a.Z };
            foreach (Cuboidf c in boxes)
            {
                if (c == null) continue;
                double[] lo = { x + c.X1 + 0.02, y + c.Y1 + 0.02, z + c.Z1 + 0.02 };
                double[] hi = { x + c.X2 - 0.02, y + c.Y2 - 0.02, z + c.Z2 - 0.02 };
                double t0 = 0, t1 = 1;
                bool miss = false;
                for (int k = 0; k < 3 && !miss; k++)
                {
                    if (hi[k] <= lo[k]) { miss = true; break; }
                    if (Math.Abs(dir[k]) < 1e-9)
                    {
                        if (o[k] < lo[k] || o[k] > hi[k]) miss = true;
                        continue;
                    }
                    double ta = (lo[k] - o[k]) / dir[k], tb = (hi[k] - o[k]) / dir[k];
                    if (ta > tb) { double t = ta; ta = tb; tb = t; }
                    if (ta > t0) t0 = ta;
                    if (tb < t1) t1 = tb;
                    if (t0 > t1) miss = true;
                }
                if (!miss) return true;
            }
            return false;
        }

        /// <summary>
        /// Whether the block (or what stands in the cell) at c is in plain sight from the eye: a thing smaller than its cell
        /// by its middle or its upper part; a full block by the middle of one of its open sides turned to the eye, seen
        /// just outside it. rays counts the lines tried.
        /// </summary>
        bool CellSeen(Vec3d eye, BlockPos c, ref int rays)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (eye.DistanceTo(c.X + 0.5, c.Y + 0.5, c.Z + 0.5) < 1.6) return true;
            if (SightClassOf(ba.GetBlock(c, BlockLayersAccess.Solid)) != 2)
            {
                rays++;
                if (SightClear(eye, new Vec3d(c.X + 0.5, c.Y + 0.5, c.Z + 0.5))) return true;
                rays++;
                return SightClear(eye, new Vec3d(c.X + 0.5, c.Y + 0.85, c.Z + 0.5));
            }
            var mid = new Vec3d(c.X + 0.5, c.Y + 0.5, c.Z + 0.5);
            int tried = 0;
            foreach (BlockFacing f in BlockFacing.ALLFACES)
            {
                double dot = f.Normalf.X * (eye.X - mid.X) + f.Normalf.Y * (eye.Y - mid.Y) + f.Normalf.Z * (eye.Z - mid.Z);
                if (dot <= 0.3) continue;                                           // a side turned away
                sightPos.Set(c.X + f.Normali.X, c.Y + f.Normali.Y, c.Z + f.Normali.Z);
                if (SightClassOf(ba.GetBlock(sightPos, BlockLayersAccess.Solid)) == 2) continue;     // that side is covered
                rays++;
                if (SightClear(eye, mid.AddCopy(f.Normalf.X * 0.52, f.Normalf.Y * 0.52, f.Normalf.Z * 0.52))) return true;
                if (++tried >= 3) break;
            }
            return false;
        }

        /// <summary>Whether a creature (a player, a bot, a thing on the ground) is in plain sight: its head or its middle.</summary>
        bool EntitySeen(Vec3d eye, Entity e, ref int rays)
        {
            Vec3d p = e.ServerPos.XYZ;
            if (eye.DistanceTo(p) < 1.6) return true;
            double h = e.SelectionBox != null ? Math.Max(0.2, e.SelectionBox.Y2) : 1;
            rays++;
            if (SightClear(eye, p.AddCopy(0, h * 0.85, 0))) return true;
            rays++;
            return SightClear(eye, p.AddCopy(0, h * 0.45, 0));
        }

        // ---- sight[] ----

        class Glimpse
        {
            public Vec3d Pos;           // where it is (blocks: the cell's corner)
            public BlockPos Cell;       // a block's cell
            public Entity Ent;          // a creature's body
            public double D;
            public bool Ice;            // a water cell frozen over
        }

        class Seen
        {
            public string What, Kind, Name, Extra, Group;
            public int Tier, Count = 1;
            public double Link;         // things of the same group nearer than this to its nearest one are this one
            public bool Sum;            // Count adds the members' counts (stacks of a thing on the ground)
            public readonly List<Glimpse> M = new List<Glimpse>();
            public Glimpse Rep;         // the member seen
            public double Area;         // water: about how many square metres of it within sight's reach
            public bool Frozen;
        }

        double lookMs, lookMsAvg;
        int lookRays, lookCells, lookSampled, lookCands, lookPhase;
        readonly Dictionary<long, IMapChunk> lookMaps = new Dictionary<long, IMapChunk>();

        static readonly string[] Hostiles = { "drifter", "bowtorn", "shiver", "locust", "bell", "wolf", "bear", "hyena", "eidolon", "erel", "lion", "tiger", "panther", "leopard" };
        static readonly string[] NotCreatures = { "butterfly", "armorstand", "strawdummy" };
        static readonly string[] Devices = { "chest", "trunk", "crate", "labeledchest", "barrel", "storagevessel", "anvil", "quern", "forge", "bloomery",
            "clayoven", "firepit", "helvehammer", "pulverizer", "trough", "henbox", "bed-", "statictranslocator", "translocator", "windmillrotor" };

        internal static bool IsHostile(string code)
        {
            foreach (string h in Hostiles) if (code.StartsWith(h, StringComparison.Ordinal)) return true;
            return false;
        }

        /// <summary>
        /// Looks round (see the class's summary) and keeps what it sees as sight[] for the state; with notice=true, what
        /// comes into sight goes to the soul as notices (Notices.cs).
        /// </summary>
        void LookAbout(bool notice)
        {
            var watch = Stopwatch.StartNew();
            Vec3d eye = EyeAt(bot.ServerPos.XYZ);
            rayCells = 0;
            lookMaps.Clear();
            lookPhase = (lookPhase + 1) & 3;
            var cands = new List<Seen>();
            SightEntities(eye, cands);
            SightObjects(eye, cands);
            var water = new List<Glimpse>();
            var weight = new List<double>();
            lookSampled = SightGround(eye, cands, water, weight);
            SightRuins(eye, cands);
            List<Seen> all = Cluster(cands);
            all.AddRange(Waters(eye, water, weight));
            lookCands = all.Count;
            all.Sort((a, b) => a.Tier != b.Tier ? b.Tier.CompareTo(a.Tier) : a.M[0].D.CompareTo(b.M[0].D));
            int rays = 0;
            var seen = new List<Seen>();
            foreach (Seen s in all)
            {
                if (seen.Count >= SightMax || rays >= SightRays) break;
                for (int i = 0; i < s.M.Count && i < 3 && s.Rep == null; i++)
                {
                    Glimpse g = s.M[i];
                    bool ok = g.Ent != null ? EntitySeen(eye, g.Ent, ref rays) : CellSeen(eye, g.Cell, ref rays);
                    if (ok) s.Rep = g;
                }
                if (s.Rep != null) seen.Add(s);
            }
            seen.Sort((a, b) => a.Tier != b.Tier ? b.Tier.CompareTo(a.Tier) : a.Rep.D.CompareTo(b.Rep.D));
            var arr = new JArray();
            foreach (Seen s in seen) arr.Add(SeenJson(s));
            sightNow = arr;
            lookRays = rays;
            lookCells = rayCells;
            if (notice) NoticeSeen(seen);
            watch.Stop();
            lookMs = watch.Elapsed.TotalMilliseconds;
            lookMsAvg = lookMsAvg <= 0 ? lookMs : lookMsAvg * 0.9 + lookMs * 0.1;
        }

        JObject SeenJson(Seen s)
        {
            Glimpse g = s.Rep;
            var j = new JObject { ["what"] = s.What, ["kind"] = s.Kind };
            if (!string.IsNullOrEmpty(s.Name)) j["name"] = s.Name;
            j["pos"] = g.Cell != null ? new JArray(g.Cell.X, g.Cell.Y, g.Cell.Z)
                : new JArray(Math.Round(g.Pos.X, 1), Math.Round(g.Pos.Y, 1), Math.Round(g.Pos.Z, 1));
            j["d"] = Math.Round(g.D, 1);
            string extra = s.Extra;
            if (s.Area > 0) extra = s.Frozen ? "ice, ~" + (int)s.Area + " m2 in reach" : "~" + (int)s.Area + " m2 in reach";
            if (!string.IsNullOrEmpty(extra)) j["extra"] = extra;
            if (s.Count > 1) j["n"] = s.Count;
            if (g.Ent != null) j["id"] = g.Ent.EntityId;
            return j;
        }

        static Seen One(string what, string kind, string group, int tier, double link, Glimpse g)
        {
            var s = new Seen { What = what, Kind = kind, Group = group, Tier = tier, Link = link };
            s.M.Add(g);
            return s;
        }

        Glimpse CellGlimpse(Vec3d eye, BlockPos p)
        {
            BlockPos c = p.Copy();
            return new Glimpse { Cell = c, Pos = new Vec3d(c.X, c.Y, c.Z), D = eye.DistanceTo(c.X + 0.5, c.Y + 0.5, c.Z + 0.5) };
        }

        /// <summary>People, bots, traders, creatures and things on the ground round the eye.</summary>
        void SightEntities(Vec3d eye, List<Seen> cands)
        {
            Entity[] found = sapi.World.GetEntitiesAround(eye, SightEntitiesR, 32, e => e != null && e.Alive && e.EntityId != bot.EntityId);
            foreach (Entity e in found)
            {
                Vec3d p = e.ServerPos.XYZ;
                double d = eye.DistanceTo(p);
                if (d > SightEntitiesR) continue;
                var g = new Glimpse { Ent = e, Pos = p, D = d };
                var item = e as EntityItem;
                if (item != null)
                {
                    ItemStack st = item.Itemstack;
                    if (st == null || st.Collectible == null || d > SightItemsR) continue;
                    string code = CodeOf(st);
                    Seen s = One(code, "item", "item:" + code, 6, 3, g);
                    s.Count = st.StackSize;
                    s.Sum = true;
                    s.Name = st.GetName();
                    cands.Add(s);
                    continue;
                }
                ClaudeBotSystem other = BotOf(e);
                if (other != null)
                {
                    Seen s = One("bot", "bot", null, 9, 0, g);
                    s.Name = other.botName;
                    string held = CodeOf(other.bot.RightHandItemSlot);
                    if (held != null) s.Extra = "holds " + held;
                    cands.Add(s);
                    continue;
                }
                var pe = e as EntityPlayer;
                if (pe != null && pe.Player != null)
                {
                    var sp = pe.Player as IServerPlayer;
                    if (sp == null || sp.ConnectionState != EnumClientState.Playing) continue;
                    if (pe.Player.WorldData != null && pe.Player.WorldData.CurrentGameMode == EnumGameMode.Spectator) continue;
                    Seen s = One("player", "player", null, 10, 0, g);
                    s.Name = pe.Player.PlayerName;
                    string held = CodeOf(pe.RightHandItemSlot);
                    if (held != null) s.Extra = "holds " + held;
                    cands.Add(s);
                    continue;
                }
                string ecode = e.Code == null ? "" : e.Code.Path;
                if (e is EntityTrader)
                {
                    Seen s = One(e.Code.ToShortString(), "trader", null, 9, 0, g);
                    s.Name = e.GetName();
                    cands.Add(s);
                    continue;
                }
                if (!(e is EntityAgent)) continue;          // a falling block, an arrow, a boat
                bool junk = false;
                foreach (string j in NotCreatures) if (ecode.StartsWith(j, StringComparison.Ordinal)) junk = true;
                if (junk) continue;
                bool hostile = IsHostile(ecode);
                Seen c = One(e.Code.ToShortString(), "entity", "ent:" + ecode, hostile ? 9 : 7, 8, g);
                c.Name = e.GetName();
                if (hostile) c.Extra = "hostile";
                cands.Add(c);
            }
        }

        /// <summary>Things of the game's block entities round the eye: fire, crops, bushes, fruit trees, doors, chests and devices.</summary>
        void SightObjects(Vec3d eye, List<Seen> cands)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize, r = SightBlocksR;
            int bx = (int)Math.Floor(eye.X), by = (int)Math.Floor(eye.Y), bz = (int)Math.Floor(eye.Z);
            if (chunkEntitiesProp == null) chunkEntitiesProp = typeof(IWorldChunk).GetProperty("BlockEntities");
            if (chunkEntitiesProp == null) return;
            int maxCy = sapi.WorldManager.MapSizeY / cs - 1;
            for (int cx = FloorDiv(bx - r, cs); cx <= FloorDiv(bx + r, cs); cx++)
            {
                for (int cz = FloorDiv(bz - r, cs); cz <= FloorDiv(bz + r, cs); cz++)
                {
                    for (int cy = Math.Max(0, (by - 32) / cs); cy <= Math.Min(maxCy, (by + 32) / cs); cy++)
                    {
                        IWorldChunk ch = ba.GetChunk(cx, cy, cz);
                        var list = ch == null ? null : chunkEntitiesProp.GetValue(ch) as System.Collections.IDictionary;
                        if (list == null || list.Count == 0) continue;
                        foreach (object v in list.Values)
                        {
                            var be = v as BlockEntity;
                            if (be == null || be.Block == null || be.Block.Code == null || be.Pos == null) continue;
                            BlockPos p = be.Pos;
                            if (Math.Abs(p.Y - by) > 32) continue;
                            double d = eye.DistanceTo(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
                            if (d > r) continue;
                            Seen s = SightObject(eye, be, p);
                            if (s != null) cands.Add(s);
                        }
                    }
                }
            }
        }

        static System.Reflection.FieldInfo hiveFlowers, hiveSkepToPop, hivePopStart, hivePopAfter, hiveCooldown;

        /// <summary>
        /// A hive in the words of its block info as a player reads it (BlockEntityBeehive.GetBlockInfo: «Цветов рядом: N»,
        /// «Will swarm in approx. N days»): «пчёлы, цветов 12, рой через 3 дн.»; a skep's combs ready — «соты готовы».
        /// The counts are the game's private fields (reflection); without them, «пчёлы».
        /// </summary>
        string HiveWords(BlockEntityBeehive hive)
        {
            var parts = new List<string> { "пчёлы" };
            try
            {
                const System.Reflection.BindingFlags F = System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance;
                Type t = typeof(BlockEntityBeehive);
                if (hiveFlowers == null)
                {
                    hiveFlowers = t.GetField("quantityNearbyFlowers", F);
                    hiveSkepToPop = t.GetField("skepToPop", F);
                    hivePopStart = t.GetField("beginPopStartTotalHours", F);
                    hivePopAfter = t.GetField("popHiveAfterHours", F);
                    hiveCooldown = t.GetField("cooldownUntilTotalHours", F);
                }
                if (hiveFlowers != null) parts.Add("цветов " + (int)hiveFlowers.GetValue(hive));
                double now = sapi.World.Calendar.TotalHours;
                if (hiveSkepToPop != null && hiveSkepToPop.GetValue(hive) != null && hivePopStart != null && hivePopAfter != null
                    && hiveCooldown != null && now > (double)hiveCooldown.GetValue(hive))
                {
                    double days = ((double)hivePopStart.GetValue(hive) + (float)hivePopAfter.GetValue(hive) - now) / sapi.World.Calendar.HoursPerDay;
                    parts.Add(days > 1.5 ? "рой через " + Math.Round(days) + " дн." : "рой скоро");
                }
            }
            catch (Exception) { }
            if (hive.Harvestable) parts.Add("соты готовы");
            return string.Join(", ", parts.ToArray());
        }

        Seen SightObject(Vec3d eye, BlockEntity be, BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string code = be.Block.Code.Path, full = be.Block.Code.ToShortString();
            BEBehaviorBurning burn = be.GetBehavior<BEBehaviorBurning>();
            if (burn != null && burn.IsBurning)
            {
                Seen s = One(full, "block", "fire", 9, 4, CellGlimpse(eye, p));
                s.Extra = "burning";
                return s;
            }
            bool lit = be is BlockEntityFirepit fp && fp.IsBurning || be is BlockEntityForge fo && fo.IsBurning
                || be is BlockEntityBloomery bl && bl.IsBurning || be is BlockEntityOven ov && ov.IsBurning
                || be is BlockEntityPitKiln pk && pk.Lit || be is BlockEntityCharcoalPit cp && cp.Lit;
            if (lit)
            {
                Seen s = One(full, "block", "firelit", 8, 0, CellGlimpse(eye, p));
                s.Extra = "lit";
                return s;
            }
            // A fire gone out with finished food lying in its output (16.11 «Проба» Зарево: roasts cut off by a new order or a
            // restart left the done pieces for a day — nobody saw them): as a player sees the food in the fire's window. The
            // residents' routine takes it (firefood.py, `fireout done=true`). A burning fire is not reported (its cook is at it).
            if (be is BlockEntityFirepit cold)
            {
                ItemStack outp = cold.Inventory[2].Itemstack;
                if (outp != null && !IsRot(outp) && (outp.Collectible.NutritionProps != null || outp.Collectible is BlockCookedContainerBase))
                {
                    Seen s = One(full, "block", "firefood:" + p.X + "," + p.Y + "," + p.Z, 5, 0, CellGlimpse(eye, p));
                    s.Extra = "done " + outp.Collectible.Code.Path + " x" + outp.StackSize;
                    return s;
                }
            }
            if (be is BlockEntityFarmland)
            {
                BlockPos up = p.UpCopy();
                var crop = ba.GetBlock(up) as BlockCrop;
                if (crop == null || crop.CropProps == null || crop.CurrentCropStage < crop.CropProps.GrowthStages) return null;
                Seen s = One(crop.Code.ToShortString(), "block", "crop:" + CropKind(crop), 6, 6, CellGlimpse(eye, up));
                s.Extra = "ripe";
                return s;
            }
            if (IsBush(be.Block))
            {
                BEBehaviorFruitingBush fb = be.GetBehavior<BEBehaviorFruitingBush>();
                Glimpse g = CellGlimpse(eye, p);
                string stage = fb == null || fb.BState == null || g.D > BushStageR ? null : BushStages[(int)fb.BState.Growthstate];
                bool ripe = stage == "ripe";
                Seen s = One(full, "block", "bush:" + be.Block.Variant["type"] + (ripe ? ":ripe" : ""), ripe ? 6 : 5, 5, g);
                s.Extra = stage;
                return s;
            }
            var part = be as BlockEntityFruitTreePart;
            if (part != null)
            {
                if (part.FoliageState != EnumFoliageState.Ripe || part.PartType == EnumTreePartType.Stem) return null;
                BlockPos root = part.RootOff == null ? p : p.AddCopy(part.RootOff.X, part.RootOff.Y, part.RootOff.Z);
                Seen s = One("fruittree-" + (part.TreeType ?? "?"), "block", "tree:" + root.X + "," + root.Y + "," + root.Z, 6, 99, CellGlimpse(eye, p));
                s.Extra = "ripe";
                return s;
            }
            BEBehaviorDoor door = be.GetBehavior<BEBehaviorDoor>();
            if (door != null)
            {
                Seen s = One(full, "block", "door", 3, 2.5, CellGlimpse(eye, p));
                s.Extra = door.Opened ? "open" : "shut";
                return s;
            }
            // Bees: a wild hive or a populated skep (the game's code is skep-reed-populated-east, so «skep-populated» never
            // matched one), with what a player sees looking at it — the flowers round it, a swarm coming, combs ready (e349).
            if (be is BlockEntityBeehive hive)
            {
                Seen s = One(full, "block", "bees", 4, 3, CellGlimpse(eye, p));
                s.Extra = HiveWords(hive);
                return s;
            }
            // What lies stacked on the ground, and what a burnt-out pit kiln left in its pit: the game makes the kiln a
            // ground storage of the fired pieces, which the eyes did not see (21.10 lab: pots fired and never taken out;
            // Велимир: «ямы в списке видимого теперь нет»). A kiln built and not lit is a pit kiln of its own.
            if (be is BlockEntityPitKiln)
            {
                Seen s = One(full, "block", "dev:pitkiln", 3, 3, CellGlimpse(eye, p));
                s.Extra = "не зажжена";
                return s;
            }
            var pile = be as BlockEntityGroundStorage;
            if (pile != null && !pile.Inventory.Empty)
            {
                ItemSlot first = null;
                foreach (ItemSlot sl in pile.Inventory) if (!sl.Empty) { first = sl; break; }
                bool inPit = true;          // sunk in the ground: firm on all four sides (not PitProblem's fire safety)
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    Block nb = ba.GetBlock(p.AddCopy(f));
                    if (nb.Replaceable >= 6000 || !nb.SideSolid[f.Opposite.Index]) inPit = false;
                }
                Seen s = One(first.Itemstack.Collectible.Code.ToShortString(), "item", (inPit ? "pit:" : "pile:") + first.Itemstack.Collectible.Code.Path,
                    inPit ? 5 : 2, 2, CellGlimpse(eye, p));
                s.Extra = (inPit ? "в яме " : "сложено на земле ") + pile.TotalStackSize;
                return s;
            }
            foreach (string dv in Devices)
            {
                if (!code.StartsWith(dv, StringComparison.Ordinal)) continue;
                return One(full, "block", "dev:" + dv, 2, 3, CellGlimpse(eye, p));
            }
            return null;
        }

        /// <summary>A crop's kind without its stage: crop-cabbage-5 → crop-cabbage.</summary>
        static string CropKind(Block b)
        {
            string c = b.Code.Path;
            int k = c.LastIndexOf('-');
            return k > 0 ? c.Substring(0, k) : c;
        }

        IMapChunk LookMap(int x, int z)
        {
            int cx = x >> 5, cz = z >> 5;
            long key = ((long)cx << 32) | (uint)cz;
            IMapChunk mc;
            if (!lookMaps.TryGetValue(key, out mc))
            {
                mc = sapi.WorldManager.GetMapChunk(cx, cz);
                lookMaps[key] = mc;
            }
            return mc;
        }

        /// <summary>
        /// The ground round the eye: mushrooms, bits of ore, wild ripe crops, a wildfire, water. Each column's top by the rain
        /// map, what lies on it, and what lies on the bare ground under a crown or a roof. Returns how many cells it read.
        /// </summary>
        int SightGround(Vec3d eye, List<Seen> cands, List<Glimpse> water, List<double> weight)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize, r = SightBlocksR;
            int ex = (int)Math.Floor(eye.X), ey = (int)Math.Floor(eye.Y), ez = (int)Math.Floor(eye.Z);
            var pos = new BlockPos(0, 0, 0, 0);
            int read = 0;
            int ph = lookPhase;
            int[] ys = new int[3];
            for (int dx = -r; dx <= r; dx++)
            {
                for (int dz = -r; dz <= r; dz++)
                {
                    int dd = dx * dx + dz * dz;
                    if (dd > r * r) continue;
                    bool near = dd <= SightNearAll * SightNearAll;
                    if (!near && (((dx & 1) != (ph & 1)) || ((dz & 1) != (ph >> 1)))) continue;     // every other column, in turn
                    int x = ex + dx, z = ez + dz;
                    IMapChunk mc = LookMap(x, z);
                    if (mc == null || mc.RainHeightMap == null) continue;
                    int lx = x & (cs - 1), lz = z & (cs - 1);
                    int top = mc.RainHeightMap[lz * cs + lx];
                    int ground = mc.WorldGenTerrainHeightMap == null ? -1 : mc.WorldGenTerrainHeightMap[lz * cs + lx];
                    int ny = 0;
                    ys[ny++] = top;
                    ys[ny++] = top + 1;
                    if (ground > 0 && ground + 1 < top) ys[ny++] = ground + 1;
                    for (int k = 0; k < ny; k++)
                    {
                        int y = ys[k];
                        if (y <= 0 || Math.Abs(y - ey) > 32) continue;
                        pos.Set(x, y, z);
                        read++;
                        if (k == 0)
                        {
                            Block fl = ba.GetBlock(pos, BlockLayersAccess.Fluid);
                            bool ice = fl != null && fl.Code != null && fl.Code.Path.StartsWith("lakeice", StringComparison.Ordinal);
                            if (fl != null && fl.Id != 0 && fl.Code != null && (ice || fl.Code.Path.Contains("water")))
                            {
                                Glimpse w = CellGlimpse(eye, pos);
                                w.Ice = ice;
                                water.Add(w);
                                weight.Add(near ? 1 : 4);
                                continue;
                            }
                        }
                        Block b = ba.GetBlock(pos, BlockLayersAccess.Solid);
                        if (b == null || b.Id == 0 || b.Code == null) continue;
                        string code = b.Code.Path;
                        if (code.StartsWith("lakeice", StringComparison.Ordinal))
                        {
                            Glimpse w = CellGlimpse(eye, pos);
                            w.Ice = true;
                            water.Add(w);
                            weight.Add(near ? 1 : 4);
                            continue;
                        }
                        if (b is BlockMushroom)
                            cands.Add(One(b.Code.ToShortString(), "block", "mush:" + CropKind(b), 5, 6, CellGlimpse(eye, pos)));
                        else if (code.StartsWith("looseores-", StringComparison.Ordinal))
                            cands.Add(One(b.Code.ToShortString(), "block", "ore:" + CropKind(b), 5, 6, CellGlimpse(eye, pos)));
                        else if (k == 0 && code.StartsWith("rawclay-", StringComparison.Ordinal))
                            // Clay out on the surface, as a player sees its colour in the ground (20.10 lab: Ульяна walked by it
                            // and her eyes kept nothing of it).
                            cands.Add(One(b.Code.ToShortString(), "block", "clay:" + b.FirstCodePart(1), 4, 6, CellGlimpse(eye, pos)));
                        else if (code == "fire")
                        {
                            Seen s = One(b.Code.ToShortString(), "block", "fire", 9, 4, CellGlimpse(eye, pos));
                            s.Extra = "burning";
                            cands.Add(s);
                        }
                        else if (b is BlockCrop crop && crop.CropProps != null && crop.CurrentCropStage >= crop.CropProps.GrowthStages
                            && !(ba.GetBlock(pos.DownCopy()) is BlockFarmland))
                        {
                            Seen s = One(b.Code.ToShortString(), "block", "crop:" + CropKind(b), 6, 6, CellGlimpse(eye, pos));
                            s.Extra = "ripe, wild";
                            cands.Add(s);
                        }
                    }
                }
            }
            return read;
        }

        static System.Reflection.PropertyInfo structuresProp;

        /// <summary>Ruins and old settlements the world generator left round the eye, where their ground is open to the sky.</summary>
        void SightRuins(Vec3d eye, List<Seen> cands)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (structuresProp == null) structuresProp = typeof(IMapRegion).GetProperty("GeneratedStructures");
            if (structuresProp == null) return;
            int size = ba.RegionSize, r = SightRuinsR;
            int ex = (int)Math.Floor(eye.X), ez = (int)Math.Floor(eye.Z);
            var done = new HashSet<long>();
            for (int rx = FloorDiv(ex - r - 64, size); rx <= FloorDiv(ex + r + 64, size); rx++)
            {
                for (int rz = FloorDiv(ez - r - 64, size); rz <= FloorDiv(ez + r + 64, size); rz++)
                {
                    IMapRegion region = ba.GetMapRegion(rx, rz);
                    var list = region == null ? null : structuresProp.GetValue(region) as System.Collections.IEnumerable;
                    if (list == null) continue;
                    foreach (object o in list)
                    {
                        var gs = o as GeneratedStructure;
                        if (gs == null || gs.Location == null || gs.Code == null) continue;
                        string c = gs.Code.ToLowerInvariant();
                        string extra = c.Contains("ruin") ? "ruin" : c.Contains("village") || c.Contains("town") || c.Contains("city") ? "old settlement"
                            : c.Contains("trader") ? "trader camp" : null;
                        if (extra == null) continue;
                        Cuboidi l = gs.Location;
                        // The structure's nearest column to the eye, and its middle: where its own ground is the top.
                        int nx = Math.Max(l.X1, Math.Min(l.X2, ex)), nz = Math.Max(l.Z1, Math.Min(l.Z2, ez));
                        if (Math.Sqrt(Sq(nx + 0.5 - eye.X) + Sq(nz + 0.5 - eye.Z)) > r) continue;
                        if (!done.Add(((long)l.X1 << 40) ^ ((long)l.Z1 << 16) ^ l.Y1)) continue;
                        Seen s = null;
                        foreach (int[] col in new[] { new[] { nx, nz }, new[] { (l.X1 + l.X2) / 2, (l.Z1 + l.Z2) / 2 } })
                        {
                            IMapChunk mc = LookMap(col[0], col[1]);
                            if (mc == null || mc.RainHeightMap == null) continue;
                            int top = mc.RainHeightMap[(col[1] & 31) * 32 + (col[0] & 31)];
                            if (top < l.Y1 - 1 || top > l.Y2 + 1) continue;             // its ground is under the land: buried
                            Glimpse g = CellGlimpse(eye, new BlockPos(col[0], top, col[1], 0));
                            if (s == null)
                            {
                                string name = gs.Code;
                                int slash = name.IndexOf('/');
                                if (slash > 0) name = name.Substring(0, slash);
                                if (name.EndsWith(".json", StringComparison.Ordinal)) name = name.Substring(0, name.Length - 5);
                                s = One(gs.Code, "block", null, 5, 0, g);
                                s.Name = name;
                                s.Extra = extra;
                            }
                            else s.M.Add(g);
                        }
                        if (s != null) cands.Add(s);
                    }
                }
            }
        }

        /// <summary>Things of a kind close together are one: the nearest first, the others counted in it.</summary>
        static List<Seen> Cluster(List<Seen> cands)
        {
            cands.Sort((a, b) => a.M[0].D.CompareTo(b.M[0].D));
            var res = new List<Seen>();
            var groups = new Dictionary<string, List<Seen>>();
            foreach (Seen c in cands)
            {
                if (c.Group == null || c.Link <= 0)
                {
                    res.Add(c);
                    continue;
                }
                List<Seen> l;
                if (!groups.TryGetValue(c.Group, out l)) groups[c.Group] = l = new List<Seen>();
                Seen into = null;
                Vec3d p = c.M[0].Pos;
                foreach (Seen s in l)
                {
                    Vec3d q = s.M[0].Pos;
                    if (Math.Sqrt(Sq(p.X - q.X) + Sq(p.Y - q.Y) + Sq(p.Z - q.Z)) <= s.Link) { into = s; break; }
                }
                if (into == null)
                {
                    l.Add(c);
                    res.Add(c);
                    continue;
                }
                into.M.Add(c.M[0]);
                into.Count += c.Sum ? c.Count : 1;
            }
            return res;
        }

        /// <summary>The water cells seen on the ground, joined into bodies (columns within 2 of each other, heights within 3); the nearest first.</summary>
        static List<Seen> Waters(Vec3d eye, List<Glimpse> cells, List<double> weight)
        {
            var res = new List<Seen>();
            if (cells.Count == 0) return res;
            var at = new Dictionary<long, int>();
            for (int i = 0; i < cells.Count; i++) at[ColKey(cells[i].Cell.X, cells[i].Cell.Z)] = i;
            var done = new bool[cells.Count];
            for (int i = 0; i < cells.Count; i++)
            {
                if (done[i]) continue;
                var body = new List<int>();
                var todo = new Queue<int>();
                todo.Enqueue(i);
                done[i] = true;
                while (todo.Count > 0)
                {
                    int k = todo.Dequeue();
                    body.Add(k);
                    BlockPos c = cells[k].Cell;
                    for (int ox = -2; ox <= 2; ox++)
                    {
                        for (int oz = -2; oz <= 2; oz++)
                        {
                            int j;
                            if ((ox == 0 && oz == 0) || !at.TryGetValue(ColKey(c.X + ox, c.Z + oz), out j) || done[j]) continue;
                            if (Math.Abs(cells[j].Cell.Y - c.Y) > 3) continue;
                            done[j] = true;
                            todo.Enqueue(j);
                        }
                    }
                }
                body.Sort((a, b) => cells[a].D.CompareTo(cells[b].D));
                var s = new Seen { What = "water", Kind = "block", Tier = 4 };
                int ice = 0;
                foreach (int k in body)
                {
                    s.M.Add(cells[k]);
                    s.Area += weight[k];
                    if (cells[k].Ice) ice++;
                }
                s.Frozen = ice * 2 > body.Count;
                if (s.Frozen) s.What = "lakeice";
                res.Add(s);
            }
            return res;
        }

        static long ColKey(int x, int z) => ((long)x << 32) ^ (uint)z;
    }
}
