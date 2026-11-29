using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The bot's eyes (17.10.2026: «универсальная команда для дешёвого поиска всего — блок, сущность или особое
    /// место… но чтобы боты не абузили: руду под землёй найти нельзя, поверхностные залежи — только в 128 блоках, иначе надо
    /// перемещаться… симулировать реальное зрение игрока без сканирования сотен чанков»).
    ///
    /// see [what=a,b|~part] [kind=block|tree|object|entity|item] [wood=oak] [has=item] [n=12] [r=…]
    ///
    /// What a player standing there would see, from what the game itself keeps:
    /// - near: the air round the eyes, flooded through what does not block the sight (air, plants, water, glass) up to
    ///   24 blocks — a room, a cellar, a cave, a mine; whatever borders that air is seen;
    /// - far: only with the sky in sight (the near air reaches above the ground): what lies on the surface — the top block
    ///   of a column by the game's rain height map, or a side open to a lower neighbour (a cliff, a pit's wall). Nothing
    ///   under the ground, under a roof, in a closed room. Surface deposits and trees up to 128, objects and creatures 64,
    ///   small things on the ground 24. Since 20.10 (soul.md, honest eyes) only what a line of sight from the eye reaches
    ///   (Eyes.cs SightClear): not behind a hill, a house, a thick crown or land not loaded — nearest first, up to 300 lines
    ///   an order; a creature under a crown is seen when the line reaches it;
    /// - what is in a chest or a barrel only from near (8, as a player looks at it); piles and racks show theirs;
    /// - cheap: a chunk is read only when its palette holds the block looked for; objects come from the chunks' block
    ///   entity lists, creatures from the game's own query round a point. The land within the look's radius is asked to
    ///   load (23.10, as a player's view): the first look at new land says so, the next one a few seconds on sees it.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int SeeNear = 24, SeeNearCells = 40000, SeeBand = 48;
        const int SeeBlocks = 128, SeeObjects = 64, SeeCreatures = 64, SeeItems = 24, SeeClose = 8;

        class Sight
        {
            public Vec3d Eye;
            public HashSet<long> Near = new HashSet<long>();
            public bool Sky;
            public int Unloaded;
            public int Rays;            // lines of sight tried for the far view (FarSeen)
            public bool Short;          // ran out of them: the farther ones were not looked over
        }

        const int SeeRays = 300;        // lines of sight a see order may try for the far view

        /// <summary>
        /// The far view (20.10, soul.md: honest eyes): a block or a creature on the surface counts as seen only with a
        /// clear line of sight from the eye (Eyes.cs SightClear) — not behind a hill, a house, a thick crown or land not
        /// loaded. Tried nearest first, up to SeeRays lines an order.
        /// </summary>
        bool FarSeen(Sight s, BlockPos p, bool tree = false)
        {
            if (s.Rays >= SeeRays)
            {
                s.Short = true;
                return false;
            }
            if (!tree) return CellSeen(s.Eye, p, ref s.Rays);
            // A tree by its trunk: the foot's log or the two above it, whichever is wood.
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int k = 0; k <= 3; k += k == 0 ? 1 : 2)
            {
                BlockPos q = p.AddCopy(0, k, 0);
                if (k > 0 && !IsTreeWood(ba.GetBlock(q))) continue;
                if (CellSeen(s.Eye, q, ref s.Rays)) return true;
            }
            return false;
        }

        bool FarSeen(Sight s, Entity e)
        {
            if (s.Rays >= SeeRays)
            {
                s.Short = true;
                return false;
            }
            return EntitySeen(s.Eye, e, ref s.Rays);
        }

        /// <summary>How a cell is seen: 0 not, 1 next to the air round the eyes (near), 2 on the surface — seen if a line of sight reaches it.</summary>
        int SightOf(Sight s, int x, int y, int z, int range, bool tree = false)
        {
            double d = Math.Sqrt(Sq(x + 0.5 - s.Eye.X) + Sq(z + 0.5 - s.Eye.Z));
            if (d > range) return 0;
            if (s.Near.Contains(VKey(x, y, z)) || s.Near.Contains(VKey(x + 1, y, z)) || s.Near.Contains(VKey(x - 1, y, z))
                || s.Near.Contains(VKey(x, y + 1, z)) || s.Near.Contains(VKey(x, y - 1, z)) || s.Near.Contains(VKey(x, y, z + 1))
                || s.Near.Contains(VKey(x, y, z - 1))) return 1;
            return InSight(s, x, y, z, range, tree) ? 2 : 0;
        }

        static long VKey(int x, int y, int z) => ((long)(x + 4000000) << 32) ^ ((long)(z + 4000000) << 8) ^ (long)y;

        static bool SeeThrough(Block b)
        {
            if (b == null || b.Id == 0) return true;
            var m = b.BlockMaterial;
            if (m == EnumBlockMaterial.Plant || m == EnumBlockMaterial.Glass || b.IsLiquid()) return true;
            return b.CollisionBoxes == null || b.CollisionBoxes.Length == 0;
        }

        /// <summary>The top of a column by the game's rain map (what rain falls on), or -1 when its chunk is not loaded.</summary>
        int RainTop(int x, int z)
        {
            int cs = GlobalConstants.ChunkSize;
            IMapChunk mc = sapi.WorldManager.GetMapChunk(FloorDiv(x, cs), FloorDiv(z, cs));
            if (mc == null || mc.RainHeightMap == null) return -1;
            int lx = x - FloorDiv(x, cs) * cs, lz = z - FloorDiv(z, cs) * cs;
            return mc.RainHeightMap[lz * cs + lx];
        }

        int GroundTop(int x, int z)
        {
            int cs = GlobalConstants.ChunkSize;
            IMapChunk mc = sapi.WorldManager.GetMapChunk(FloorDiv(x, cs), FloorDiv(z, cs));
            if (mc == null || mc.WorldGenTerrainHeightMap == null) return -1;
            int lx = x - FloorDiv(x, cs) * cs, lz = z - FloorDiv(z, cs) * cs;
            return mc.WorldGenTerrainHeightMap[lz * cs + lx];
        }

        Sight LookRound()
        {
            if (bot == null) throw new TaskFail("I am not in the world: I see nothing");
            var s = new Sight { Eye = bot.ServerPos.XYZ.Add(0, bot.LocalEyePos.Y, 0) };
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int ex = (int)Math.Floor(s.Eye.X), ey = (int)Math.Floor(s.Eye.Y), ez = (int)Math.Floor(s.Eye.Z);
            var todo = new Queue<int[]>();
            todo.Enqueue(new[] { ex, ey, ez });
            todo.Enqueue(new[] { ex, ey - 1, ez });
            var pos = new BlockPos(0, 0, 0, 0);
            int[][] dirs = { new[] { 1, 0, 0 }, new[] { -1, 0, 0 }, new[] { 0, 1, 0 }, new[] { 0, -1, 0 }, new[] { 0, 0, 1 }, new[] { 0, 0, -1 } };
            while (todo.Count > 0 && s.Near.Count < SeeNearCells)
            {
                int[] c = todo.Dequeue();
                long k = VKey(c[0], c[1], c[2]);
                if (s.Near.Contains(k)) continue;
                pos.Set(c[0], c[1], c[2]);
                if (!SeeThrough(ba.GetBlock(pos))) continue;
                s.Near.Add(k);
                if (!s.Sky)
                {
                    int top = RainTop(c[0], c[2]);
                    if (top >= 0 && c[1] > top) s.Sky = true;
                }
                foreach (int[] d in dirs)
                {
                    int x = c[0] + d[0], y = c[1] + d[1], z = c[2] + d[2];
                    if (Math.Abs(x - ex) > SeeNear || Math.Abs(y - ey) > SeeNear || Math.Abs(z - ez) > SeeNear) continue;
                    if (!s.Near.Contains(VKey(x, y, z))) todo.Enqueue(new[] { x, y, z });
                }
            }
            return s;
        }

        /// <summary>Whether a block (or what stands in that cell) is in sight: next to the near air, or out on the surface.</summary>
        bool InSight(Sight s, int x, int y, int z, int range, bool tree = false)
        {
            double d = Math.Sqrt(Sq(x + 0.5 - s.Eye.X) + Sq(z + 0.5 - s.Eye.Z));
            if (d > range) return false;
            if (s.Near.Contains(VKey(x, y, z)) || s.Near.Contains(VKey(x + 1, y, z)) || s.Near.Contains(VKey(x - 1, y, z))
                || s.Near.Contains(VKey(x, y + 1, z)) || s.Near.Contains(VKey(x, y - 1, z)) || s.Near.Contains(VKey(x, y, z + 1))
                || s.Near.Contains(VKey(x, y, z - 1))) return true;
            if (!s.Sky || Math.Abs(y - s.Eye.Y) > SeeBand) return false;
            if (tree)
            {
                int g = GroundTop(x, z);                     // a trunk standing on the ground, under its own crown
                return g >= 0 && y >= g - 4;
            }
            int top = RainTop(x, z);
            if (top < 0) { s.Unloaded++; return false; }
            if (y >= top) return true;                       // the top of the column, or on it
            int[][] side = { new[] { 1, 0 }, new[] { -1, 0 }, new[] { 0, 1 }, new[] { 0, -1 } };
            foreach (int[] o in side)
            {
                int t = RainTop(x + o[0], z + o[1]);
                if (t >= 0 && t < y) return true;           // a cliff or a pit's wall: its side open to the air
            }
            return false;
        }

        static bool CodeLike(string code, string[] pats)
        {
            if (pats == null || pats.Length == 0) return true;
            foreach (string p in pats)
            {
                if (string.IsNullOrEmpty(p)) continue;
                if (p[0] == '~' ? code.Contains(p.Substring(1)) : code.StartsWith(p)) return true;
            }
            return false;
        }

        static string[] Pats(JToken t)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            if (t is JArray a)
            {
                var l = new List<string>();
                foreach (JToken v in a) l.Add(((string)v ?? "").ToLowerInvariant());
                return l.ToArray();
            }
            return ((string)t ?? "").ToLowerInvariant().Split(new[] { ',', '|' }, StringSplitOptions.RemoveEmptyEntries);
        }

        string SeeOrder(JObject o)
        {
            string kind = ((string)o["kind"] ?? "block").ToLowerInvariant();
            string[] what = Pats(o["what"] ?? o["text"]);
            int n = Math.Max(1, Math.Min(32, (int?)o["n"] ?? 12));
            int max = kind == "object" ? SeeObjects : kind == "entity" ? SeeCreatures : kind == "item" ? SeeItems : SeeBlocks;
            int r = Math.Max(1, Math.Min(max, (int?)o["r"] ?? max));
            Sight s = LookRound();
            // The land within the look is asked to load, as a player's view loads it (23.10 «Рудный Ключ»: alone, a bot
            // keeps only the 3×3 columns round itself, so its «128 m» was 32–64 — Милава stood 98 m from open red clay,
            // «часть округи не загружена», and told the village there was no clay). Kept a while (Keep), let go as it walks on.
            int loading = kind == "entity" || kind == "item" ? 0
                : LoadArea((int)Math.Floor(s.Eye.X) - r, (int)Math.Floor(s.Eye.Z) - r, (int)Math.Floor(s.Eye.X) + r, (int)Math.Floor(s.Eye.Z) + r);
            var lines = new List<KeyValuePair<double, string>>();
            string note = "";
            if (kind == "entity" || kind == "item") SeeCreatures_(s, o, what, r, kind == "item", lines);
            else if (kind == "object") note = SeeObjects_(s, o, what, r, lines, n);
            else SeeBlocks_(s, o, what, r, kind == "tree", lines, n);
            lines.Sort((a, b) => a.Key.CompareTo(b.Key));
            var sb = new StringBuilder();
            for (int i = 0; i < lines.Count && i < n; i++) sb.Append(lines[i].Value).Append('\n');
            if (lines.Count == 0) sb.Append("I see none within ").Append(r).Append(" m\n");
            sb.Append("(").Append(s.Sky ? "out under the sky: the surface up to " + r + " m in plain sight and the air round me" : "no sky in sight (underground, indoors): only round me, up to " + SeeNear + " m")
              .Append(note).Append(loading > 0 ? "; part of the land round is loading now (" + loading + " map columns), look again in a few seconds"
                  : s.Unloaded > 0 ? "; part of the land round is not loaded, not seen" : "")
              .Append(s.Short ? "; I looked over the nearest ones only, farther ones may be in sight too" : "").Append(")");
            return sb.ToString();
        }

        void SeeBlocks_(Sight s, JObject o, string[] what, int r, bool tree, List<KeyValuePair<double, string>> lines, int n)
        {
            string wood = ((string)o["wood"] ?? "").ToLowerInvariant();
            if (!tree && (what == null || what.Length == 0)) throw new TaskFail("what=… (a block code or its start: ore-, clay, peat; ~part for a part of it)");
            System.Func<Block, bool> match = tree
                ? (System.Func<Block, bool>)(b => IsTreeWood(b) && (wood.Length == 0 || b.Code.Path.Contains(wood)))
                : (b => b.Code != null && CodeLike(b.Code.Path, what));
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize;
            var isMatch = new bool[sapi.World.Blocks.Count];
            var ids = new List<int>();
            for (int i = 0; i < sapi.World.Blocks.Count; i++)
            {
                Block b = sapi.World.Blocks[i];
                if (b == null || b.Id == 0 || b.Code == null || b.BlockId >= isMatch.Length || !match(b)) continue;
                if (!isMatch[b.BlockId]) ids.Add(b.BlockId);
                isMatch[b.BlockId] = true;
            }
            if (ids.Count == 0) return;
            int bx = (int)Math.Floor(s.Eye.X), by = (int)Math.Floor(s.Eye.Y), bz = (int)Math.Floor(s.Eye.Z);
            int cy1 = Math.Max(0, (by - SeeBand) / cs), cy2 = Math.Min(sapi.WorldManager.MapSizeY / cs - 1, (by + SeeBand) / cs);
            var pos = new BlockPos(0, 0, 0, 0);
            var feet = new List<BlockPos>();
            var nearFeet = new HashSet<long>();                 // trees by the air round the eyes: seen without a line
            var found = new List<KeyValuePair<double, BlockPos>>();
            var nearCells = new HashSet<long>();
            for (int cx = FloorDiv(bx - r, cs); cx <= FloorDiv(bx + r, cs); cx++)
            {
                for (int cz = FloorDiv(bz - r, cs); cz <= FloorDiv(bz + r, cs); cz++)
                {
                    if (sapi.WorldManager.GetMapChunk(cx, cz) == null) { s.Unloaded++; continue; }
                    for (int cy = cy1; cy <= cy2; cy++)
                    {
                        IWorldChunk ch = ba.GetChunk(cx, cy, cz);
                        if (ch == null) continue;
                        ch.Unpack_ReadOnly();
                        var data = ch.Data;
                        if (data == null) continue;
                        bool any = false;
                        foreach (int id in ids) if (data.ContainsBlock(id)) { any = true; break; }
                        if (!any) continue;
                        int cells = cs * cs * cs;
                        for (int i = 0; i < cells; i++)
                        {
                            int id = data[i];
                            if (id <= 0 || id >= isMatch.Length || !isMatch[id]) continue;
                            int x = cx * cs + i % cs, y = cy * cs + i / (cs * cs), z = cz * cs + (i / cs) % cs;
                            pos.Set(x, y, z);
                            if (tree && !IsTrunkFoot(pos)) continue;
                            int how = SightOf(s, x, y, z, r, tree);
                            if (how == 0) continue;
                            if (tree)
                            {
                                feet.Add(pos.Copy());
                                if (how == 1) nearFeet.Add(VKey(x, y, z));
                                continue;
                            }
                            found.Add(new KeyValuePair<double, BlockPos>(Math.Sqrt(Sq(x + 0.5 - s.Eye.X) + Sq(z + 0.5 - s.Eye.Z)), pos.Copy()));
                            if (how == 1) nearCells.Add(VKey(x, y, z));
                        }
                    }
                }
            }
            if (!tree)
            {
                // Nearest first; on the surface only what a line of sight reaches (FarSeen), until n are seen.
                found.Sort((a, b) => a.Key.CompareTo(b.Key));
                // wild=true: what grows on farmland is somebody's bed, not a wild plant (e12, 12.11 «Проба»: the nearest 32
                // crops round the village were all its own garden, and «где дикая рожь» could never show a wild one).
                bool wild = (bool?)o["wild"] ?? false;
                int took = 0;
                foreach (KeyValuePair<double, BlockPos> f in found)
                {
                    if (took >= n) break;
                    BlockPos p = f.Value;
                    if (wild)
                    {
                        Block under = ba.GetBlock(p.DownCopy());
                        if (under != null && under.Code != null && under.Code.Path.StartsWith("farmland", StringComparison.Ordinal)) continue;
                    }
                    if (!nearCells.Contains(VKey(p.X, p.Y, p.Z)) && !FarSeen(s, p)) continue;
                    took++;
                    double d = f.Key;
                    Block seenBlock = ba.GetBlock(p);
                    // A berry bush: its berries some way off, its info close (Bushes.cs) — «где ягоды» tells the ripe ones.
                    string bush = BushSeenText(p, seenBlock, s.Eye.DistanceTo(MidOf(p)));
                    lines.Add(new KeyValuePair<double, string>(d, P(p) + " " + seenBlock.Code.ToShortString() + " (" + N(d) + " m"
                        + (bush.Length > 0 ? ", " + bush : "") + ")"));
                }
                return;
            }
            feet.Sort((a, b) => (Sq(a.X - s.Eye.X) + Sq(a.Z - s.Eye.Z)).CompareTo(Sq(b.X - s.Eye.X) + Sq(b.Z - s.Eye.Z)));
            var shown = new List<BlockPos>();
            foreach (BlockPos p in OneFootPerTree(feet, Math.Max(n, 1) * 6))
            {
                if (shown.Count >= Math.Max(n, 1) * 2) break;
                if (!nearFeet.Contains(VKey(p.X, p.Y, p.Z)) && !FarSeen(s, p, true)) continue;
                shown.Add(p);
            }
            foreach (BlockPos p in shown)
            {
                double d = Math.Sqrt(Sq(p.X + 0.5 - s.Eye.X) + Sq(p.Z + 0.5 - s.Eye.Z));
                int logs = TreeLogs(p);
                lines.Add(new KeyValuePair<double, string>(d, P(p) + " " + ba.GetBlock(p).Code.ToShortString() + " (" + N(d) + " m, " + logs
                    + (logs == 1 ? " log" : " logs") + (logs < GrownTreeLogs ? ", young" : "") + ")"));
            }
        }

        /// <summary>Objects of the game (block entities): an anvil, a forge, a barrel, a chest, a bloomery, a charcoal pit...</summary>
        string SeeObjects_(Sight s, JObject o, string[] what, int r, List<KeyValuePair<double, string>> lines, int n)
        {
            string has = ((string)o["has"] ?? "").ToLowerInvariant();
            if ((what == null || what.Length == 0) && has.Length == 0) throw new TaskFail("what=… (anvil, forge, barrel, chest…) or has=item");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize;
            int bx = (int)Math.Floor(s.Eye.X), by = (int)Math.Floor(s.Eye.Y), bz = (int)Math.Floor(s.Eye.Z);
            if (chunkEntitiesProp == null) chunkEntitiesProp = typeof(IWorldChunk).GetProperty("BlockEntities");
            int closed = 0;
            var found = new List<KeyValuePair<double, BlockEntity>>();
            var nearOnes = new HashSet<BlockEntity>();
            for (int cx = FloorDiv(bx - r, cs); cx <= FloorDiv(bx + r, cs); cx++)
            {
                for (int cz = FloorDiv(bz - r, cs); cz <= FloorDiv(bz + r, cs); cz++)
                {
                    if (sapi.WorldManager.GetMapChunk(cx, cz) == null) { s.Unloaded++; continue; }
                    for (int cy = Math.Max(0, (by - SeeBand) / cs); cy <= (by + SeeBand) / cs; cy++)
                    {
                        IWorldChunk ch = ba.GetChunk(cx, cy, cz);
                        var all = ch == null || chunkEntitiesProp == null ? null : chunkEntitiesProp.GetValue(ch) as System.Collections.IDictionary;
                        if (all == null) continue;
                        foreach (object v in all.Values)
                        {
                            var be = v as BlockEntity;
                            if (be == null || be.Block == null || be.Block.Code == null) continue;
                            string code = be.Block.Code.Path;
                            if (what != null && what.Length > 0 && !CodeLike(code, what)) continue;
                            BlockPos p = be.Pos;
                            int how = SightOf(s, p.X, p.Y, p.Z, r);
                            if (how == 0) continue;
                            if (how == 1) nearOnes.Add(be);
                            found.Add(new KeyValuePair<double, BlockEntity>(Math.Sqrt(Sq(p.X + 0.5 - s.Eye.X) + Sq(p.Z + 0.5 - s.Eye.Z)), be));
                        }
                    }
                }
            }
            // Nearest first; on the surface only what a line of sight reaches (FarSeen), until n are told.
            found.Sort((a, b) => a.Key.CompareTo(b.Key));
            foreach (KeyValuePair<double, BlockEntity> f in found)
            {
                if (lines.Count >= n) break;
                BlockEntity be = f.Value;
                string code = be.Block.Code.Path;
                BlockPos p = be.Pos;
                if (!nearOnes.Contains(be) && !FarSeen(s, p)) continue;
                double d = f.Key;
                IInventory inv = InventoryAt(be);
                bool open = be is BlockEntityGroundStorage || code.StartsWith("toolrack") || code.StartsWith("shelf")
                    || code.StartsWith("displaycase") || code.StartsWith("moldrack") || code.StartsWith("trough");
                bool close = Math.Sqrt(Sq(p.X + 0.5 - s.Eye.X) + Sq(p.Y + 0.5 - s.Eye.Y) + Sq(p.Z + 0.5 - s.Eye.Z)) <= SeeClose;
                bool shut = ShutAway(be);               // a lid hides what is inside from beside it too (StoreLooks.cs)
                bool seeInside = inv != null && !shut && (close || open && d <= 32);
                if (has.Length > 0)
                {
                    if (inv == null) continue;
                    if (!seeInside) { closed++; continue; }
                    bool holds = false;
                    for (int i = 0; i < inv.Count && !holds; i++)
                        holds = !inv[i].Empty && inv[i].Itemstack.Collectible.Code.Path.StartsWith(has);
                    if (!holds) continue;
                }
                var line = new StringBuilder();
                line.Append(P(p)).Append(' ').Append(be.Block.Code.ToShortString()).Append(" (").Append(N(d)).Append(" m");
                if (seeInside && !inv.Empty) line.Append("; holds: ").Append(InvText(inv));
                else if (inv != null && !seeInside) line.Append("; closed, inside not seen from here");
                if (close && !shut)
                {
                    var info = new StringBuilder();     // what a player reads looking at it: fill, heat, burning…
                    try { be.GetBlockInfo(null, info); }
                    catch (Exception) { }
                    string text = NoTags(info.ToString()).Trim().Replace("\r", "").Replace("\n", "; ");
                    if (text.Length > 0) line.Append("; ").Append(text.Length > 160 ? text.Substring(0, 160) + "…" : text);
                }
                // A skep full of comb looks it (the game's harvestable shape), near or far; its block info does not say (e349).
                if (be is BlockEntityBeehive hive && hive.Harvestable) line.Append("; honeycomb ready");
                line.Append(')');
                lines.Add(new KeyValuePair<double, string>(d, line.ToString()));
            }
            return closed > 0 ? "; " + closed + " closed stores in sight: what is inside them is not seen from here" : "";
        }

        /// <summary>Creatures and things lying on the ground, in sight.</summary>
        void SeeCreatures_(Sight s, JObject o, string[] what, int r, bool items, List<KeyValuePair<double, string>> lines)
        {
            Entity[] found = sapi.World.GetEntitiesAround(s.Eye, r, SeeBand, e => e != null && e.Alive && (bot == null || e.EntityId != bot.EntityId));
            // Nearest first: a creature out on the surface only with a clear line of sight to it (not behind a hill or a house).
            Array.Sort(found, (a, b) => a.ServerPos.SquareDistanceTo(s.Eye).CompareTo(b.ServerPos.SquareDistanceTo(s.Eye)));
            foreach (Entity e in found)
            {
                bool isItem = e is EntityItem;
                if (isItem != items) continue;
                string code = isItem ? ((EntityItem)e).Itemstack?.Collectible?.Code?.Path ?? "" : e.Code?.Path ?? "";
                if (!CodeLike(code, what)) continue;
                int x = (int)Math.Floor(e.ServerPos.X), y = (int)Math.Floor(e.ServerPos.Y), z = (int)Math.Floor(e.ServerPos.Z);
                bool seen = s.Near.Contains(VKey(x, y, z)) || s.Near.Contains(VKey(x, y + 1, z));
                if (!seen && s.Sky)
                {
                    // Under a crown too, if the line reaches it (before 20.10: only on top of the land, but through hills).
                    int top = RainTop(x, z);
                    seen = top >= 0 && Math.Sqrt(Sq(e.ServerPos.X - s.Eye.X) + Sq(e.ServerPos.Z - s.Eye.Z)) <= r && FarSeen(s, e);
                }
                if (!seen) continue;
                double d = Math.Sqrt(Sq(e.ServerPos.X - s.Eye.X) + Sq(e.ServerPos.Z - s.Eye.Z));
                var line = new StringBuilder();
                line.Append(x).Append(' ').Append(y).Append(' ').Append(z).Append(' ').Append(isItem ? "item:" : "entity:").Append(code)
                    .Append(" (").Append(N(d)).Append(" m");
                if (isItem) line.Append(", x").Append(((EntityItem)e).Itemstack?.StackSize ?? 1);
                else
                {
                    string name = e.GetName();
                    if (!string.IsNullOrEmpty(name) && name != code) line.Append(", ").Append(name);
                    if (e is EntityPlayer) line.Append(", player");
                    if (e is EntityTrader) line.Append(", trader");
                }
                line.Append(')');
                lines.Add(new KeyValuePair<double, string>(d, line.ToString()));
            }
        }
    }
}
