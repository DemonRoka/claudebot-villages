using System;
using System.Collections.Generic;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// A mine dug the way a player digs one (18.10: «прокопка неписями спуска вниз, так чтобы можно было
    /// подниматься, спускаться… винтовой лестницей или ступеньками; замеры геологическим молотком; прокопка к
    /// месторождению; сбор месторождения с возможностью подбирать все ресурсы»):
    ///  spiral — a stair winding down round a pillar of rock left standing: 3×3, every step a block lower than the last,
    ///           four blocks of room over each (a bot steps up a block, a player jumps it; stair blocks may go in later),
    ///           a node probe in its wall every few levels, a lit torch held in the dark, a hollow under a step floored;
    ///  drift  — a gallery three high out of a step of the stair, the probe in the face ahead every few cells;
    ///  vein   — every block of ore in sight round about (seen from the air the bot stands in, never through rock), a
    ///           little rock broken where one is out of reach, all that falls picked up, a fresh look after each block.
    /// Where, how deep and what next is minespiral.py's (or the agent's); every order is bounded and says what it saw.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        // The eight cells round the pillar, clockwise seen from above (x east, z south), from the north-west corner.
        static readonly int[][] SpiralRing = { new[] { -1, -1 }, new[] { 0, -1 }, new[] { 1, -1 }, new[] { 1, 0 }, new[] { 1, 1 }, new[] { 0, 1 }, new[] { -1, 1 }, new[] { -1, 0 } };
        const int SpiralRoom = 4;       // over each step: three for a body rising over its edge (game-facts), one for stair blocks
        const int SpiralClutterLook = 3;    // a step blocked by a loose block is passed when the stair is dug within this under it
        const int DriftRoom = 3;
        const int VeinDown = 3;         // `vein` goes at most this far below where it began (down= to change; e377)

        /// <summary>Open cells right under p, up to max: the ore under one's feet over a hole is no step down but a fall.</summary>
        int OpenUnder(BlockPos p, int max)
        {
            int n = 0;
            for (BlockPos c = p.DownCopy(); n < max && Free(c); c = c.DownCopy()) n++;
            return n;
        }

        /// <summary>The stair: the pillar's column, the feet level of step 0, where step 0 is on the ring and which way it turns.</summary>
        class Spiral
        {
            public int Cx, Top, Cz, S0, Dir, Bottom;
            public int Feet(int k) => Top - k;
            public int Last => Top - Bottom;
            public int[] Col(int k)
            {
                int i = ((S0 + Dir * k) % 8 + 8) % 8;
                return new[] { Cx + SpiralRing[i][0], Cz + SpiralRing[i][1] };
            }
            public BlockPos Cell(int k, int dy = 0)
            {
                int[] c = Col(k);
                return new BlockPos(c[0], Top - k + dy, c[1], 0);
            }
            public Vec3d Stand(int k)
            {
                int[] c = Col(k);
                return new Vec3d(c[0] + 0.5, Top - k, c[1] + 0.5);
            }
            public bool Inside(int x, int z) => Math.Abs(x - Cx) <= 1 && Math.Abs(z - Cz) <= 1;
            public JObject Json() => new JObject { ["at"] = new JArray(Cx, Top, Cz), ["s0"] = S0, ["dir"] = Dir, ["bottom"] = Bottom };
        }

        Spiral SpiralOf(JObject o)
        {
            var a = o["at"] as JArray;
            if (a == null || a.Count != 3) throw new TaskFail("at=[x,y,z]: the pillar's column and the feet level of the top step of the stair");
            var sp = new Spiral { Cx = (int)a[0], Top = (int)a[1], Cz = (int)a[2] };
            sp.S0 = (((o["s0"] != null ? (int)o["s0"] : 0) % 8) + 8) % 8;
            string d = o["dir"] == null ? "1" : o["dir"].ToString().ToLowerInvariant();
            sp.Dir = d == "-1" || d == "ccw" ? -1 : 1;
            sp.Bottom = Math.Max(6, Math.Min(sp.Top - 1, o["bottom"] != null ? (int)o["bottom"] : sp.Top - 120));
            return sp;
        }

        /// <summary>A cell the body passes through: nothing that collides (air, a torch, grass), no water or lava in it.</summary>
        bool MineOpen(BlockPos p) => Free(p) && sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Fluid).Id == 0;

        bool StepDone(Spiral sp, int k)
        {
            for (int dy = 0; dy < SpiralRoom; dy++) if (!MineOpen(sp.Cell(k, dy))) return false;
            return FullCube(sapi.World.BlockAccessor.GetBlock(sp.Cell(k, -1), BlockLayersAccess.Solid));
        }

        /// <summary>
        /// A step whose room something loose fills — a block put or fallen there: soil, gravel, sand, cobble, clutter; no
        /// rock or ore, no water — on a firm floor. Cleared by hand on the way, as a player clears his own stair.
        /// </summary>
        bool StepCluttered(Spiral sp, int k)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (!FullCube(ba.GetBlock(sp.Cell(k, -1), BlockLayersAccess.Solid))) return false;
            bool any = false;
            for (int dy = 0; dy < SpiralRoom; dy++)
            {
                BlockPos p = sp.Cell(k, dy);
                if (ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) return false;
                if (Free(p)) continue;
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (!MineDiggable(b) || MineNatural(b)) return false;
                any = true;
            }
            return any;
        }

        /// <summary>
        /// The lowest step of the stair dug so far, from the top (−1: not even the mouth). The bot's own shaft, read as it
        /// stands. A step blocked by something loose (StepCluttered) while the stair goes on dug within SpiralClutterLook
        /// steps under it is no end of the stair: «Брод» №28 (01.11) — Велимир's way out of the deep put a block of soil on
        /// his stair's 4th step, and the next morning `spiral down` took the stair of 46 steps for one of 3, three times.
        /// </summary>
        int SpiralDone(Spiral sp)
        {
            int k = -1;
            while (k < sp.Last)
            {
                if (StepDone(sp, k + 1)) { k++; continue; }
                if (!StepCluttered(sp, k + 1)) break;
                bool on = false;
                for (int j = k + 2; j <= Math.Min(sp.Last, k + 1 + SpiralClutterLook) && !on; j++) on = StepDone(sp, j);
                if (!on) break;
                k++;
            }
            return k;
        }

        int OnSpiralStep(Spiral sp, int done)
        {
            Vec3d at = bot.ServerPos.XYZ;
            int bx = (int)Math.Floor(at.X), bz = (int)Math.Floor(at.Z);
            for (int k = 0; k <= Math.Max(0, done); k++)
            {
                int[] c = sp.Col(k);
                if (c[0] == bx && c[1] == bz && Math.Abs(at.Y - sp.Feet(k)) < 0.7) return k;
            }
            return -1;
        }

        /// <summary>The pillar and the floor of every step dug: what holds the stair up, never dug by a gallery or the vein.</summary>
        System.Func<BlockPos, bool> SpiralKeep(Spiral sp, int done)
        {
            var floors = new HashSet<long>();
            for (int k = 0; k <= done; k++) floors.Add(Key(sp.Cell(k, -1)));
            return p => (p.X == sp.Cx && p.Z == sp.Cz && p.Y >= sp.Bottom - 2 && p.Y <= sp.Top + 3) || floors.Contains(Key(p));
        }

        int FreeSlots()
        {
            int free = 0;
            for (int i = 0; bag != null && i < bag.Count; i++) if (bag[i].Empty) free++;
            return free;
        }

        /// <summary>Natural ground a miner digs through: rock, ore, soil, gravel, sand, clay, and what grows or lies on them.</summary>
        bool MineDiggable(Block b)
        {
            if (b == null || b.Code == null) return false;
            if (MineNatural(b) || MineCover(b) || MineClutter(b)) return true;
            string c = b.Code.Path;
            if (c.StartsWith("gravel-") || c.StartsWith("sand-") || c.StartsWith("rawclay-") || c.StartsWith("peat-") || c.StartsWith("crackedrock-")
                || c.StartsWith("loose") || c.StartsWith("snowlayer") || c.StartsWith("tallgrass-") || c.StartsWith("flower-") || c.StartsWith("mushroom-")
                || c.StartsWith("saltpeter") || c.StartsWith("packeddirt")) return true;
            return b.BlockMaterial == EnumBlockMaterial.Plant || b.BlockMaterial == EnumBlockMaterial.Leaves || b.BlockMaterial == EnumBlockMaterial.Snow;
        }

        /// <summary>The ores asked for, by the second or third part of their code; coal, copper, tin, iron… stand for their ores.</summary>
        static List<string> OreParts(string what, out bool any)
        {
            var parts = new List<string>();
            foreach (string raw in (what ?? "any").ToLowerInvariant().Split(new[] { ',', '|', ' ', ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string w = raw.StartsWith("ore-") ? raw.Substring(4) : raw;
                switch (w)
                {
                    case "coal": case "уголь": parts.Add("bituminouscoal"); parts.Add("lignite"); parts.Add("anthracite"); break;
                    case "copper": case "медь": parts.Add("nativecopper"); parts.Add("malachite"); break;
                    case "tin": case "олово": parts.Add("cassiterite"); break;
                    case "iron": case "железо": parts.Add("hematite"); parts.Add("limonite"); parts.Add("magnetite"); break;
                    case "zinc": case "цинк": parts.Add("sphalerite"); break;
                    case "lead": case "свинец": parts.Add("galena"); break;
                    case "bismuth": case "висмут": parts.Add("bismuthinite"); break;
                    case "gold": case "золото": parts.Add("quartz_nativegold"); parts.Add("nativegold"); break;
                    case "silver": case "серебро": parts.Add("quartz_nativesilver"); parts.Add("galena_nativesilver"); parts.Add("nativesilver"); break;
                    default: parts.Add(w); break;
                }
            }
            any = parts.Count == 0 || parts.Contains("any") || parts.Contains("all") || parts.Contains("ore") || parts.Contains("руда");
            return parts;
        }

        static System.Func<Block, bool> OreBlock(List<string> parts, bool any)
        {
            string[] set = parts.ToArray();
            return b =>
            {
                if (b == null || b.Code == null || !b.Code.Path.StartsWith("ore-")) return false;
                if (any) return true;
                string p1 = b.FirstCodePart(1), p2 = b.FirstCodePart(2);
                foreach (string s in set) if (s == p1 || s == p2) return true;
                return false;
            };
        }

        /// <summary>
        /// Ore the bot sees from where it stands: blocks with a face open to the air it is in (the cave, the gallery, the stair),
        /// within r — never through rock, never a hollow behind a wall. Nearest first; others: the ore seen not asked for.
        /// </summary>
        List<BlockPos> SeenOre(int r, System.Func<Block, bool> match, HashSet<long> skip, List<BlockPos> others)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos start = bot.ServerPos.AsBlockPos;
            var seen = new HashSet<long>();
            var found = new List<BlockPos>();
            var queue = new List<BlockPos> { start.Copy(), start.UpCopy() };
            foreach (BlockPos q in queue) seen.Add(Key(q));
            for (int i = 0; i < queue.Count && i < 6000; i++)
            {
                foreach (BlockFacing f in BlockFacing.ALLFACES)
                {
                    BlockPos n = queue[i].AddCopy(f);
                    if (Math.Abs(n.X - start.X) > r || Math.Abs(n.Y - start.Y) > r || Math.Abs(n.Z - start.Z) > r) continue;
                    long key = Key(n);
                    if (seen.Contains(key)) continue;
                    if (ba.GetChunkAtBlockPos(n) == null) { seen.Add(key); continue; }
                    Block b = ba.GetBlock(n, BlockLayersAccess.Solid);
                    if (b != null && b.Code != null && b.Code.Path.StartsWith("ore-"))
                    {
                        seen.Add(key);
                        if (match(b) && (skip == null || !skip.Contains(key))) found.Add(n);
                        else if (others != null) others.Add(n);
                        continue;
                    }
                    if (FullCube(b)) continue;          // rock: a wall, not looked into
                    seen.Add(key);
                    queue.Add(n);
                }
            }
            Vec3d eye = EyeAt(bot.ServerPos.XYZ);
            found.Sort((a, b) => eye.SquareDistanceTo(a.X + 0.5, a.Y + 0.5, a.Z + 0.5).CompareTo(eye.SquareDistanceTo(b.X + 0.5, b.Y + 0.5, b.Z + 0.5)));
            return found;
        }

        /// <summary>
        /// The ore in sight a dig or a gallery stops for — never what holds the stair up (keep: the pillar, a step's floor):
        /// the vein does not take it, so the stop came again a step later and the stair went down a step a round (e409, 20.10
        /// Нарам at steps 52–58). That ore goes into held instead, a row each, for the miner's own swap (minespiral.py).
        /// </summary>
        List<BlockPos> SeenOreToStop(System.Func<Block, bool> match, System.Func<BlockPos, bool> keep, JArray held, HashSet<long> heldKeys)
        {
            var stopFor = new List<BlockPos>();
            foreach (BlockPos p in SeenOre(5, match, null, null))
            {
                if (!keep(p)) stopFor.Add(p);
                else if (heldKeys.Add(Key(p)) && held.Count < 24) held.Add(OreRow(p));
            }
            return stopFor;
        }

        /// <summary>The rock a natural block is of: «claystone» of rock-claystone and of ore-bituminouscoal-claystone; null
        /// for soil, gravel, air.</summary>
        string RockOf(BlockPos p)
        {
            Block b = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
            string c = b == null || b.Code == null ? "" : b.Code.Path;
            if (c.StartsWith("rock-")) return c.Substring(5);
            if (c.StartsWith("ore-") && c.LastIndexOf('-') > 3) return c.Substring(c.LastIndexOf('-') + 1);
            return null;
        }

        JObject OreRow(BlockPos p)
        {
            Block b = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
            return new JObject { ["code"] = b.Code == null ? "?" : b.Code.Path, ["pos"] = new JArray(p.X, p.Y, p.Z), ["reach"] = CanHit(p) };
        }

        /// <summary>
        /// In the dark a lit torch from the bag into the empty left hand, as a player carries one down a mine (18.10,
        /// the player: «нпс может не ставить факелы, он может держать факел в руках, это хватит для ролеплея»): no torch is set,
        /// no work waits for light. TorchTick (Night.cs) puts it back in the light.
        /// </summary>
        void HoldTorch()
        {
            ItemSlot left = bot.LeftHandItemSlot;
            if (left == null || !left.Empty || MineLight(bot.ServerPos.AsBlockPos.UpCopy()) >= 7) return;
            int i = BagFind(IsLitTorch);
            if (i < 0 || bag[i].TryPutInto(sapi.World, left, 1) <= 0) return;
            bag[i].MarkDirty();
            left.MarkDirty();
            SaveBag();
            SyncGear();
        }

        /// <summary>
        /// The tool a block needs, of a tier that takes it, into the hand before the swing: the first pickaxe in the bag (a
        /// copper one) is no good for coal in shale when an iron one is there too (18.10 sandbox: «pickaxe-copper is too weak»).
        /// </summary>
        void EquipFor(Block b)
        {
            EnumTool? kind = ToolFor(b);
            if (kind == null) return;
            EquipLeast(kind.Value, b.RequiredMiningTier);       // the weakest that takes it (Mining.cs, «Брод» №45)
        }

        /// <summary>A block to floor a hollow with: firm, falls not, keeps nothing (soil, cobblestone, rock).</summary>
        bool MineFiller(ItemStack st)
        {
            Block b = st == null ? null : st.Collectible as Block;
            if (b == null || !FullCube(b) || b.EntityClass != null || b.GetBehavior<BlockBehaviorUnstableFalling>() != null) return false;
            string c = b.Code.Path;
            return c.StartsWith("soil-") || c.StartsWith("cobblestone-") || c.StartsWith("rock-") || c.StartsWith("packeddirt") || c.StartsWith("stonebricks-");
        }

        /// <summary>
        /// The floor under a step or a gallery cell: firm rock or ground stays; a hollow under it (a cave the stair broke into)
        /// gets a block of soil or cobblestone from the bag, as a player floors a gap; loose gravel over a hollow stops the work.
        /// </summary>
        IEnumerable<object> FloorUnder(BlockPos feet, string[] why, int[] filled)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos f = feet.DownCopy();
            Block b = ba.GetBlock(f, BlockLayersAccess.Solid);
            if (FullCube(b))
            {
                if (b.GetBehavior<BlockBehaviorUnstableFalling>() != null && !FullCube(ba.GetBlock(f.DownCopy(), BlockLayersAccess.Solid)))
                    why[0] = "the floor at " + P(f) + " is loose " + b.Code.Path + " over a hollow";
                yield break;
            }
            if (ba.GetBlock(f, BlockLayersAccess.Fluid).Id != 0)
            {
                why[0] = "water or lava under the floor at " + P(f);
                yield break;
            }
            if (!Free(f) && !MineDiggable(b))
            {
                why[0] = "the floor at " + P(f) + " is " + b.Code.Path + ", not ground to stand on";
                yield break;
            }
            string code = null;
            for (int i = 0; bag != null && i < bag.Count && code == null; i++)
                if (!bag[i].Empty && MineFiller(bag[i].Itemstack)) code = bag[i].Itemstack.Collectible.Code.Path;
            if (code == null)
            {
                why[0] = "a hollow under the floor at " + P(f) + " (a cave): a block of soil or cobblestone in my bag floors it";
                yield break;
            }
            string err = null;
            IEnumerator<object> put = PlaceSkill(new JObject { ["what"] = code, ["cells"] = new JArray((object)new JArray(f.X, f.Y, f.Z)), ["replace"] = !Free(f) }).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!put.MoveNext()) break;
                }
                catch (TaskFail e)
                {
                    err = e.Message;
                    break;
                }
                yield return put.Current;
            }
            if (!FullCube(ba.GetBlock(f, BlockLayersAccess.Solid))) why[0] = "could not floor the hollow at " + P(f) + (err != null ? ": " + err : "");
            else filled[0]++;
        }

        /// <summary>Water or lava in or right round a cell and the room over it: the work stops there.</summary>
        string FluidNear(BlockPos feet, int room)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int dx = -1; dx <= 1; dx++)
                for (int dz = -1; dz <= 1; dz++)
                    for (int dy = -1; dy <= room; dy++)
                    {
                        var q = feet.AddCopy(dx, dy, dz);
                        Block fl = ba.GetBlock(q, BlockLayersAccess.Fluid);
                        if (fl.Id != 0) return (fl.Code != null && fl.Code.Path.Contains("lava") ? "lava" : "water") + " at " + P(q);
                    }
            return null;
        }

        /// <summary>
        /// Digs cells in the order given (top down), each natural ground only, with the miner's checks at every block: no
        /// building or road over it, nothing loose or wet round it, a pickaxe or shovel strong enough. cut[0]: why it stopped,
        /// cut[1]: a word for that (blocked, hazard, tool, bag, water). Ore dug on the way is noted.
        /// </summary>
        IEnumerable<object> DigCells(List<BlockPos> cells, string forPlayer, System.Func<BlockPos, bool> keep, string[] cut, int[] count, JArray oreDug)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockPos p in cells)
            {
                if (ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) { cut[0] = "water or lava at " + P(p); cut[1] = "water"; yield break; }
                if (MineOpen(p)) continue;
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (keep != null && keep(p)) { cut[0] = P(p) + " holds the stair up (a step's floor or the pillar)"; cut[1] = "blocked"; yield break; }
                if (!MineDiggable(b)) { cut[0] = b.Code.ToShortString() + " at " + P(p) + " is no natural ground; not mine to dig"; cut[1] = "blocked"; yield break; }
                string w = DigRefusal(p, b, null, null, forPlayer);
                if (w != null) { cut[0] = w.Length > 0 ? w : "cannot dig at " + P(p); cut[1] = "blocked"; yield break; }
                w = MineProtected(p) ?? MineHazard(p, true);
                if (w != null) { cut[0] = w + " (at " + P(p) + ")"; cut[1] = "hazard"; yield break; }
                string hard = TooHard(new List<BlockPos> { p });
                if (hard != null) { cut[0] = hard; cut[1] = "tool"; yield break; }
                bool ore = b.Code.Path.StartsWith("ore-");
                string code = b.Code.Path;
                var outcome = new string[2];
                BlockPos at = p;
                System.Func<string> guard = () => MineBodyRisk() ?? MineHazard(at, true);
                EquipFor(b);
                foreach (object s in DigBlock(p, outcome, guard)) yield return s;
                if (outcome[1] != null) { cut[0] = outcome[1]; cut[1] = outcome[1].StartsWith("my bag") ? "bag" : "tool"; yield break; }
                if (!MineOpen(p) && ba.GetBlock(p, BlockLayersAccess.Solid).Id != 0)
                {
                    cut[0] = "could not dig " + P(p) + (outcome[0] != null ? ": " + outcome[0] : "");
                    cut[1] = outcome[0] != null && outcome[0].StartsWith("mine:") ? "hazard" : "blocked";
                    yield break;
                }
                count[0]++;
                if (ore && oreDug != null) oreDug.Add(new JObject { ["code"] = code, ["pos"] = new JArray(p.X, p.Y, p.Z), ["dug"] = true });
            }
        }

        /// <summary>
        /// What fell in the work's place (inArea): the ore, nuggets and crystals first, nearest first; the waste rock and soil
        /// only while the bag keeps four free places for ore (19.10 e339: Нарам mined 48 copper and carried off 36, with 363
        /// granite in the bag). keep: given (a seam's work), an item fallen into a pocket a block high gets the rock over it
        /// broken first. outcome[1]: the bag is full.
        /// </summary>
        IEnumerable<object> SweepMine(HashSet<long> before, Vec3d around, double r, System.Func<EntityItem, bool> inArea, string[] outcome,
            System.Func<BlockPos, bool> keep = null)
        {
            for (int guard = 0; guard < 64; guard++)
            {
                EntityItem next = null;
                double best = double.MaxValue;
                Vec3d me = bot.ServerPos.XYZ;
                bool roomy = FreeSlots() > 4;
                foreach (EntityItem ei in GroundItems(around, r, Matcher("all")))
                {
                    if (before.Contains(ei.EntityId) || !inArea(ei)) continue;
                    bool rubble = MineRubble(ei.Itemstack);
                    if (rubble && !roomy) continue;
                    double d = Sq(ei.ServerPos.X - me.X) + Sq(ei.ServerPos.Y - me.Y) + Sq(ei.ServerPos.Z - me.Z) + (rubble ? 1e4 : 0);
                    if (d < best)
                    {
                        best = d;
                        next = ei;
                    }
                }
                if (next == null) yield break;
                before.Add(next.EntityId);
                if (keep != null)
                {
                    foreach (object s in RoomOver(next, keep)) yield return s;
                }
                bool full = false;
                string fail = null;
                IEnumerator<object> take = PickUp(next).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!take.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        if (f.Message.StartsWith("my bag is full")) full = true;
                        else fail = f.Message;
                        break;
                    }
                    yield return take.Current;
                }
                if (full) { outcome[1] = "my bag is full"; yield break; }
                if (fail != null) outcome[0] = fail;
            }
        }

        /// <summary>Waste of the work: stones, soil, gravel, sand — taken up only with room in the bag to spare.</summary>
        static bool MineRubble(ItemStack st)
        {
            string c = st == null || st.Collectible == null ? "" : st.Collectible.Code.Path;
            return c.StartsWith("stone-") || c.StartsWith("soil-") || c.StartsWith("gravel-") || c.StartsWith("sand-");
        }

        /// <summary>
        /// An item fallen into a cell a block high (the pocket a seam's block leaves): the natural rock over it broken, as a
        /// player makes room to get at it — from where the bot stands, or from a place of its pocket it is hit from.
        /// </summary>
        IEnumerable<object> RoomOver(EntityItem ei, System.Func<BlockPos, bool> keep)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d at = ei.ServerPos.XYZ;
            var cell = new BlockPos((int)Math.Floor(at.X), (int)Math.Floor(at.Y + 0.01), (int)Math.Floor(at.Z), 0);
            if (RoomToStand(cell)) yield break;
            BlockPos over = cell.UpCopy();
            Block ob = ba.GetBlock(over, BlockLayersAccess.Solid);
            if (!FullCube(ob) || !(MineNatural(ob) || MineCover(ob)) || keep(over) || DigRefusal(over, ob, null, null, null) != null
                || TooHard(new List<BlockPos> { over }) != null || MineHazard(over, true) != null) yield break;
            if (!CanHit(over))
            {
                BlockPos from = HitFrom(PocketCells(8, 400), over);
                if (from == null)
                {
                    // Not to be got at from the pocket either: a way cut to it, for ore (not for a stone), a few steps.
                    if (MineRubble(ei.Itemstack)) yield break;
                    BlockPos goal = Beside(cell);
                    var moved = new int[1];
                    for (int i = 0; i < 4 && ei.Alive && !CanHit(over) && !RoomToStand(cell); i++)
                    {
                        var cutWhy = new string[1];
                        int was = moved[0];
                        foreach (object s in DigToward(goal, keep, 1, moved, cutWhy)) yield return s;
                        if (moved[0] == was) break;
                    }
                }
                else
                {
                    IEnumerator<object> walk = WalkTo(new Vec3d(from.X + 0.5, from.Y, from.Z + 0.5), 0.3, 20).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            break;
                        }
                        yield return walk.Current;
                    }
                }
                if (!ei.Alive || RoomToStand(cell)) yield break;     // taken up on the way, or room made by the way cut
                if (!CanHit(over)) yield break;
            }
            var o = new string[2];
            EquipFor(ob);
            foreach (object s in DigBlock(over, o, () => MineBodyRisk() ?? MineHazard(over, true), false, BreakWhy.Way)) yield return s;
        }

        /// <summary>What a miner keeps of what lies about before the work: stones, ore, nuggets, coal, clay, flint (the mine's own).</summary>
        static bool MineDrop(ItemStack st)
        {
            string c = st == null || st.Collectible == null ? "" : st.Collectible.Code.Path;
            return c.StartsWith("stone-") || c.StartsWith("ore-") || c.StartsWith("nugget-") || c.StartsWith("flint") || c.StartsWith("clay-")
                || c.StartsWith("gem-") || c.StartsWith("crystal") || c.StartsWith("quartz") || c.StartsWith("saltpeter") || c.StartsWith("sulfur")
                || c.StartsWith("halite") || c.StartsWith("soil-") || c.StartsWith("gravel-") || c.StartsWith("sand-") || c.Contains("coal");
        }

        /// <summary>A node probe in a wall cell of the work (the first natural rock in reach): its readings, the target found or not.</summary>
        IEnumerable<object> NodeProbe(List<BlockPos> cells, JArray probes, string[] hit, System.Func<string, bool> isTarget)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos at = null;
            foreach (BlockPos p in cells)
            {
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (b == null || b.Attributes == null || !b.Attributes["propickable"].AsBool(false) || !MineNatural(b)) continue;
                if (!CanHit(p) || MineHazard(p, true) != null) continue;
                at = p;
                break;
            }
            var row = new JObject { ["y"] = (int)Math.Floor(bot.ServerPos.Y + 0.01) };
            if (at == null)
            {
                row["error"] = "no natural rock in reach for a probe";
                probes.Add(row);
                yield break;
            }
            row["pos"] = new JArray(at.X, at.Y, at.Z);
            string err = null;
            IEnumerator<object> pr = ProspectSkill(new JObject { ["pos"] = new JArray(at.X, at.Y, at.Z), ["mode"] = "node" }).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!pr.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    err = f.Message;
                    break;
                }
                yield return pr.Current;
            }
            if (err != null)
            {
                row["error"] = err;
                probes.Add(row);
                yield break;
            }
            string st = job.Status ?? "";
            try
            {
                JObject res = JObject.Parse(st.Substring(st.IndexOf('{')));
                var readings = res["readings"] as JArray ?? new JArray();
                row["readings"] = readings;
                row["radius"] = res["radius"];
                foreach (JToken t in readings)
                    if (isTarget((string)t["ore"]) && hit[0] == null) hit[0] = (string)t["ore"] + " (" + (string)t["amount"] + ")";
            }
            catch (Exception e)
            {
                row["error"] = "the reading was not understood: " + e.Message;
            }
            probes.Add(row);
        }

        /// <summary>The walls of a step out of the stair (not the pillar, not the ring), at eye height and at the feet.</summary>
        List<BlockPos> SpiralWall(Spiral sp, int k)
        {
            var list = new List<BlockPos>();
            int[] c = sp.Col(k);
            foreach (int dy in new[] { 1, 0 })
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    int x = c[0] + f.Normali.X, z = c[1] + f.Normali.Z;
                    if (!sp.Inside(x, z)) list.Add(new BlockPos(x, sp.Feet(k) + dy, z, 0));
                }
            return list;
        }

        /// <summary>One step on the stair, precisely: onto its middle, and on the ground at its height (else it needs repair).</summary>
        IEnumerable<object> SpiralStep(Spiral sp, int k, string[] fail)
        {
            Vec3d to = sp.Stand(k);
            string why = null;
            if (!StepDone(sp, k) && StepCluttered(sp, k))
            {
                // Something loose in the step's room (SpiralDone passes it): dug out from the step beside, picked up, on.
                var cells = new List<BlockPos>();
                for (int dy = SpiralRoom - 1; dy >= 0; dy--) if (!MineOpen(sp.Cell(k, dy))) cells.Add(sp.Cell(k, dy));
                Progress("a block in the way on the stair's step " + k + " at " + P(sp.Cell(k)) + ": clearing it");
                var cut = new string[2];
                var count = new int[1];
                foreach (object s in DigCells(cells, null, SpiralKeep(sp, SpiralDone(sp)), cut, count, null)) yield return s;
                if (cut[0] != null)
                {
                    fail[0] = "the stair at step " + k + " (" + P(sp.Cell(k)) + ") is blocked and not cleared: " + cut[0];
                    yield break;
                }
                foreach (object s in PickUpStepBlocks(bot.ServerPos.XYZ, 3)) yield return s;
                Log("cleared the stair's step " + k + " at " + P(sp.Cell(k)) + " (" + count[0] + " block(s))");
            }
            IEnumerator<object> walk = WalkTo(to, 0.15, 12).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!walk.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    why = f.Message;
                    break;
                }
                yield return walk.Current;
            }
            for (int i = 0; i < 10 && !bot.OnGround; i++) yield return 0.1;       // a step down: on the ground first, then measured
            if (Math.Abs(bot.ServerPos.Y - sp.Feet(k)) > 0.4 || HorizDist(bot.ServerPos.XYZ, to) > 0.65)
                fail[0] = "the stair at step " + k + " (" + P(sp.Cell(k)) + ") is not walkable" + (why != null ? ": " + why : "") + "; now at " + P(bot.ServerPos.XYZ);
        }

        /// <summary>Up or down the stair to step target, a step at a time; from a gallery off it along that first, from outside to its mouth.</summary>
        IEnumerable<object> SpiralGo(Spiral sp, int target, int done, string[] fail)
        {
            target = Math.Max(0, Math.Min(target, Math.Max(0, done)));
            int j = OnSpiralStep(sp, done);
            if (j < 0)
            {
                // In a gallery off the stair (or below its bottom: a decline, the vein's hollows): along the ways under ground
                // to the step nearest its level first — never over the land to the mouth from down there (19.10 sandbox: «no
                // way over the land to … 123» from the copper at y 60, 27 m off the stair).
                int level = 0;
                double bestDy = double.MaxValue;
                for (int k = 1; k <= done; k++)
                {
                    double dy = Math.Abs(bot.ServerPos.Y - sp.Feet(k));
                    if (dy < bestDy - 0.01) { bestDy = dy; level = k; }
                }
                if (bot.ServerPos.Y > sp.Top - 1.5) level = 0;
                Progress(level == 0 ? "to the mouth of the mine at " + P(sp.Cell(0)) : "along the gallery to the stair at step " + level);
                string walkFail = null;
                for (int attempt = 0; attempt < 4; attempt++)
                {
                    walkFail = null;
                    IEnumerator<object> walk = WalkTo(sp.Stand(level), 0.3).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            walkFail = f.Message;
                            break;
                        }
                        yield return walk.Current;
                    }
                    // Down in a hollow the work left under the way out (ore dug out of a gallery's floor, 19.10 sandbox: two
                    // blocks under the decline): up on blocks from the bag put under the feet, as a player does, then on.
                    if (walkFail == null || OnSpiralStep(sp, done) >= 0 || bot.ServerPos.Y > sp.Feet(level) - 0.5) break;
                    var put = new int[1];
                    foreach (object s in PillarTowards(sp.Feet(level), put)) yield return s;
                    if (put[0] > 0)
                    {
                        Progress("out of a hollow in the mine: " + put[0] + " block(s) put under my feet");
                        continue;
                    }
                    // No room over the head for that (a pocket two high): a few steps cut up towards the stair, as a player
                    // digs a way out, then the walk again.
                    var moved = new int[1];
                    var cutWhy = new string[1];
                    foreach (object s in DigToward(sp.Cell(level), SpiralKeep(sp, done), 3, moved, cutWhy)) yield return s;
                    if (moved[0] == 0)
                    {
                        if (cutWhy[0] != null) walkFail += "; a way out not cut: " + cutWhy[0];
                        break;
                    }
                    Progress("out of a pocket in the mine: " + moved[0] + " step(s) cut towards the stair");
                }
                j = OnSpiralStep(sp, done);
                if (j < 0)
                {
                    foreach (object s in SpiralStep(sp, level, fail)) yield return s;
                    if (fail[0] != null)
                    {
                        if (walkFail != null) fail[0] = "cannot get to the stair: " + walkFail;
                        yield break;
                    }
                    j = level;
                }
            }
            if (j != target) Progress((j < target ? "down" : "up") + " the stair from step " + j + " to step " + target + " (y " + sp.Feet(target) + ")");
            while (j != target)
            {
                int next = j < target ? j + 1 : j - 1;
                foreach (object s in SpiralStep(sp, next, fail)) yield return s;
                if (fail[0] != null) yield break;
                j = next;
            }
        }

        /// <summary>
        /// A few steps cut from where the bot stands towards a goal cell, as a player digs a way out of a pocket: a block up a
        /// step while lower, a short side offset first (so it joins the gallery that leads there, not one beside it), three
        /// blocks of room, the floor kept or laid; natural ground only, never what holds the stair (keep). moved[0]: steps made.
        /// </summary>
        IEnumerable<object> DigToward(BlockPos goal, System.Func<BlockPos, bool> keep, int moves, int[] moved, string[] why)
        {
            var filled = new int[1];
            for (int i = 0; i < moves; i++)
            {
                BlockPos feet = BodyFeet();
                int dx = goal.X - feet.X, dz = goal.Z - feet.Z, dy = goal.Y - feet.Y;
                if (dx == 0 && dz == 0 && dy == 0) yield break;
                int ax = Math.Abs(dx), az = Math.Abs(dz);
                int sx = 0, sz = 0;
                bool sideFirst = Math.Min(ax, az) >= 1 && Math.Min(ax, az) <= 3;
                if (ax > 0 && (sideFirst ? ax <= az : ax >= az)) sx = Math.Sign(dx);
                else if (az > 0) sz = Math.Sign(dz);
                else if (ax > 0) sx = Math.Sign(dx);
                int sy = dy > 0 ? 1 : dy < 0 ? -1 : 0;
                if (sx == 0 && sz == 0)
                {
                    why[0] = "the way out is straight " + (sy > 0 ? "up" : "down");
                    yield break;
                }
                BlockPos n = feet.AddCopy(sx, sy, sz);
                if (sy < 0 && HorizDist(bot.ServerPos.XYZ, new Vec3d(feet.X + 0.5, feet.Y, feet.Z + 0.5)) > 0.25)
                {
                    // Into the middle of its cell first: at its edge the body stands on the floor in front, the very block
                    // a step down takes («someone stands on this block», sandbox e339).
                    IEnumerator<object> mid = WalkTo(new Vec3d(feet.X + 0.5, feet.Y, feet.Z + 0.5), 0.15, 4).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!mid.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            break;
                        }
                        yield return mid.Current;
                    }
                }
                var cells = new List<BlockPos>();
                if (sy > 0) cells.Add(feet.UpCopy(2));
                for (int h = 2; h >= 0; h--) cells.Add(n.UpCopy(h));
                var cut = new string[2];
                var count = new int[1];
                foreach (object s in DigCells(cells, null, keep, cut, count, null)) yield return s;
                if (cut[0] != null) { why[0] = cut[0]; yield break; }
                var floor = new string[1];
                foreach (object s in FloorUnder(n, floor, filled)) yield return s;
                if (floor[0] != null) { why[0] = floor[0]; yield break; }
                var to = new Vec3d(n.X + 0.5, n.Y, n.Z + 0.5);
                string walkWhy = null;
                IEnumerator<object> walk = WalkTo(to, 0.25, 8).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        walkWhy = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                for (int w = 0; w < 10 && !bot.OnGround; w++) yield return 0.1;
                if (HorizDist(bot.ServerPos.XYZ, to) > 0.8 || Math.Abs(bot.ServerPos.Y - n.Y) > 0.5)
                {
                    why[0] = "could not step to " + P(n) + (walkWhy != null ? ": " + walkWhy : "");
                    yield break;
                }
                moved[0]++;
            }
        }

        /// <summary>
        /// The feet cells the bot can walk to from where it stands, nearest first: a look over the pocket it is in, as a player
        /// in a mine sees where he can get to — along, a step up under room for the hop, down a block or two.
        /// </summary>
        List<BlockPos> PocketCells(int r, int cap)
        {
            BlockPos start = BodyFeet();
            var seen = new HashSet<long> { Key(start) };
            var cells = new List<BlockPos> { start };
            for (int i = 0; i < cells.Count && cells.Count < cap; i++)
            {
                BlockPos c = cells[i];
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    foreach (int dy in new[] { 0, 1, -1, -2 })
                    {
                        var n = new BlockPos(c.X + f.Normali.X, c.Y + dy, c.Z + f.Normali.Z, 0);
                        if (Math.Abs(n.X - start.X) > r || Math.Abs(n.Z - start.Z) > r || Math.Abs(n.Y - start.Y) > r) continue;
                        if (seen.Contains(Key(n)) || !Standable(n)) continue;
                        if (dy > 0 && !Free(c.UpCopy(2))) continue;                // the hop up wants room over the head
                        bool open = true;
                        for (int y = n.Y + 2; y <= c.Y + 1 && open; y++) open = Free(new BlockPos(n.X, y, n.Z, 0));
                        if (!open) continue;                                        // down: room to step over the edge
                        seen.Add(Key(n));
                        cells.Add(n);
                        break;
                    }
                }
            }
            return cells;
        }

        /// <summary>The nearest cell of the pocket from which a block is within reach and in sight, or null.</summary>
        BlockPos HitFrom(List<BlockPos> pocket, BlockPos t)
        {
            Vec3d centre = MidOf(t);
            foreach (BlockPos c in pocket)
            {
                Vec3d eye = EyeAt(new Vec3d(c.X + 0.5, c.Y, c.Z + 0.5));
                if (eye.DistanceTo(centre) <= Reach - 0.2 && InSightFrom(eye, t)) return c;
            }
            return null;
        }

        /// <summary>The feet cell beside a block on the bot's side of it, at its level: where one stands to hit it.</summary>
        BlockPos Beside(BlockPos t)
        {
            BlockPos f = BodyFeet();
            int dx = f.X - t.X, dz = f.Z - t.Z;
            if (dx == 0 && dz == 0) dx = 1;
            if (Math.Abs(dx) >= Math.Abs(dz)) return new BlockPos(t.X + Math.Sign(dx), t.Y, t.Z, 0);
            return new BlockPos(t.X, t.Y, t.Z + Math.Sign(dz), 0);
        }

        /// <summary>
        /// Back to a place in the mine from a pocket the work left the bot in, as a player gets out of the hole he dug: the
        /// walk; failing it, under the place, up on blocks from the bag; else steps cut towards it, and the walk again. why[0]:
        /// why not, when it is not there in the end. 19.10 e339: a seam followed down left Нарам at 504856 56 507919 under
        /// the drift at y 59, and the next drift's walk to its face was «stuck on the way» ×4 and «no path» ×3.
        /// </summary>
        IEnumerable<object> MineReturn(Vec3d to, System.Func<BlockPos, bool> keep, string[] why)
        {
            var goal = new BlockPos((int)Math.Floor(to.X), (int)Math.Floor(to.Y + 0.01), (int)Math.Floor(to.Z), 0);
            // (a block over it counts: a step the work floored with soil there)
            System.Func<bool> there = () => HorizDist(bot.ServerPos.XYZ, to) <= 0.8 && Math.Abs(bot.ServerPos.Y - to.Y) < 1.1;
            why[0] = null;
            for (int attempt = 0; attempt < 6 && !there(); attempt++)
            {
                string walkFail = null;
                IEnumerator<object> walk = WalkTo(to, 0.3, 30).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        walkFail = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                if (walkFail == null || there()) { why[0] = null; yield break; }
                why[0] = walkFail;
                var put = new int[1];
                if (bot.ServerPos.Y < to.Y - 0.5 && HorizDist(bot.ServerPos.XYZ, to) <= 1.2)
                {
                    foreach (object s in PillarTowards(goal.Y, put)) yield return s;
                    if (put[0] > 0) { Progress("back out of a hollow in the mine: " + put[0] + " block(s) put under my feet"); continue; }
                }
                var moved = new int[1];
                var cutWhy = new string[1];
                foreach (object s in DigToward(goal, keep, 3, moved, cutWhy)) yield return s;
                if (moved[0] > 0) { Progress("back out of a pocket in the mine: " + moved[0] + " step(s) cut towards " + P(goal)); continue; }
                if (bot.ServerPos.Y < to.Y - 0.5)
                {
                    foreach (object s in PillarTowards(goal.Y, put)) yield return s;
                    if (put[0] > 0) continue;
                }
                if (cutWhy[0] != null) why[0] += "; a way back not cut: " + cutWhy[0];
                yield break;
            }
            if (!there() && why[0] == null) why[0] = "not back at " + P(goal) + " (at " + P(bot.ServerPos.XYZ) + ")";
        }

        /// <summary>Up on blocks from the bag (soil, gravel) put under the feet with a hop, up to the level top, while there is
        /// room over the head (Pits.cs PillarUp; under a roof too — ClimbOut there wants the open sky).</summary>
        IEnumerable<object> PillarTowards(int top, int[] put)
        {
            for (int i = 0; i < 6; i++)
            {
                BlockPos feet = BodyFeet();
                if (feet.Y >= top || !Free(feet.UpCopy(2)) || WorkBlocked(feet, null) != null) yield break;
                ItemSlot slot = FillSlot();
                if (slot == null) yield break;
                var ok = new bool[1];
                foreach (object s in PillarUp(feet, slot, ok)) yield return s;
                if (!ok[0]) yield break;
                put[0]++;
            }
        }

        /// <summary>
        /// Job "spiral": act=site [near=[x,y,z]] [r=6] — a place for the stair: nine columns of natural ground under open sky,
        /// level to a block, no water, nothing built or protected; act=look — how far it is dug; act=dig [n=8] [probe=6
        /// probeFrom=y lastProbe=y ore=copper] [bottom=y] — n more steps down, a node probe in the wall every probe levels
        /// below probeFrom, stopping at ore in sight, a probe that finds the ore asked for, a full bag, water, a hazard;
        /// ore in the pillar or a step's floor is no stop, only told (stairOre);
        /// act=down [k=] / act=up — along the stair. at=[x,y,z] s0= dir= — the stair (minespiral.py keeps them).
        /// </summary>
        IEnumerable<object> SpiralSkill(JObject o)
        {
            string act = ((string)o["act"] ?? "dig").ToLowerInvariant();
            if (act == "site")
            {
                foreach (object s in SpiralSite(o)) yield return s;
                yield break;
            }
            Spiral sp = SpiralOf(o);
            for (int i = 0; i < 40 && LoadArea(sp.Cx - 8, sp.Cz - 8, sp.Cx + 8, sp.Cz + 8) > 0; i++) yield return 0.25;
            int done = SpiralDone(sp);
            JObject res = sp.Json();
            res["act"] = act;
            var fail = new string[1];
            if (act == "look")
            {
                res["steps"] = done;
                res["feet"] = sp.Feet(Math.Max(0, done));
                res["on"] = OnSpiralStep(sp, done);
                job.Status = "spiral " + res.ToString(Formatting.None);
                yield break;
            }
            if (act == "up" || act == "down")
            {
                if (done < 0) throw new TaskFail("no stair is dug at " + P(sp.Cell(0)) + " yet");
                int target = act == "up" ? 0 : Math.Min(done, o["k"] != null ? (int)o["k"] : done);
                foreach (object s in SpiralGo(sp, target, done, fail)) yield return s;
                if (fail[0] != null) throw new TaskFail(fail[0]);
                res["steps"] = done;
                res["on"] = target;
                res["feet"] = sp.Feet(target);
                job.Status = "spiral " + res.ToString(Formatting.None);
                yield break;
            }
            if (act != "dig") throw new TaskFail("spiral act=site|look|dig|down|up");
            int n = Math.Max(1, Math.Min(64, o["n"] != null ? (int)o["n"] : 8));
            int probeEvery = Math.Max(0, Math.Min(32, o["probe"] != null ? (int)o["probe"] : 0));
            int probeFrom = o["probeFrom"] != null ? (int)o["probeFrom"] : sp.Top;
            int lastProbe = o["lastProbe"] != null && o["lastProbe"].Type != JTokenType.Null ? (int)o["lastProbe"] : int.MaxValue;
            // The rocks the ore asked for lies in (the game's deposits: cassiterite only in andesite, granite, basalt,
            // peridotite, phyllite, slate): the probe goes as soon as the wall is of one of them, over probeFrom too (30.10
            // Железный Брод №20: 18 steps of claystone, no probe, the stair stood on a coal seam at y 96).
            var hostRocks = new HashSet<string>();
            foreach (string r in ((string)o["hostRocks"] ?? "").ToLowerInvariant().Split(new[] { ',', '|', ' ' }, StringSplitOptions.RemoveEmptyEntries))
                hostRocks.Add(r);
            var rocks = new JArray();           // the rocks of the walls on the way down, in order, each once
            bool anyOre;
            List<string> parts = OreParts((string)o["ore"] ?? "any", out anyOre);
            System.Func<Block, bool> wanted = OreBlock(parts, anyOre);
            var partSet = new HashSet<string>(parts);
            System.Func<string, bool> isTarget = ore => ore != null && (anyOre || partSet.Contains(ore));
            string forPlayer = ForPlayer(o);
            var probes = new JArray();
            var oreSeen = new JArray();
            var oreDug = new JArray();
            var stairOre = new JArray();
            var stairOreKeys = new HashSet<long>();
            int dug = 0;
            var filled = new int[1];
            string stop = null, why = null;
            int startDone = done;
            System.Func<EntityItem, bool> inShaft = ei => Math.Abs(ei.ServerPos.X - sp.Cx - 0.5) <= 2 && Math.Abs(ei.ServerPos.Z - sp.Cz - 0.5) <= 2
                && ei.ServerPos.Y >= sp.Bottom - 2 && ei.ServerPos.Y <= sp.Top + 4;
            var taken = new HashSet<long>();
            foreach (EntityItem ei in GroundItems(MidOf(sp.Cell(Math.Max(0, done))), 8, Matcher("all")))
                if (!MineDrop(ei.Itemstack)) taken.Add(ei.EntityId);       // someone else's things lying in it stay
            if (done >= 0)
            {
                foreach (object s in SpiralGo(sp, done, done, fail)) yield return s;
                if (fail[0] != null) { stop = fail[0]; why = "walk"; }
            }
            else if (HorizDist(bot.ServerPos.XYZ, sp.Stand(0)) > 1.6 || Math.Abs(bot.ServerPos.Y - sp.Top) > 1.5)
            {
                Progress("to the place of the mine's mouth at " + P(sp.Cell(0)));
                foreach (object s in WalkTo(sp.Stand(0), 1.2)) yield return s;
            }
            for (int k = done + 1; stop == null && k <= sp.Last && k <= startDone + n; k++)
            {
                if (k > 0 && OnSpiralStep(sp, k - 1) != k - 1)
                {
                    foreach (object s in SpiralGo(sp, k - 1, k - 1, fail)) yield return s;
                    if (fail[0] != null) { stop = fail[0]; why = "walk"; break; }
                }
                string risk = MineBodyRisk();
                if (risk != null) { stop = risk; why = "risk"; break; }
                if (FreeSlots() < 3) { stop = "my bag is full: three free places are kept for what a step gives"; why = "bag"; break; }
                HoldTorch();
                var cells = new List<BlockPos>();
                for (int dy = SpiralRoom - 1; dy >= 0; dy--) cells.Add(sp.Cell(k, dy));
                var cut = new string[2];
                var count = new int[1];
                foreach (object s in DigCells(cells, forPlayer, null, cut, count, oreDug)) yield return s;
                dug += count[0];
                if (cut[0] != null) { stop = cut[0]; why = cut[1] ?? "blocked"; break; }
                var floor = new string[1];
                foreach (object s in FloorUnder(sp.Cell(k), floor, filled)) yield return s;
                if (floor[0] != null) { stop = floor[0]; why = "floor"; break; }
                string wet = FluidNear(sp.Cell(k), SpiralRoom - 1);
                if (wet != null) { stop = wet + " by the new step"; why = "water"; break; }
                var swept = new string[2];
                foreach (object s in SweepMine(taken, MidOf(sp.Cell(k)), 6, inShaft, swept)) yield return s;
                if (swept[1] != null) { stop = swept[1]; why = "bag"; }
                foreach (object s in SpiralStep(sp, k, fail)) yield return s;
                if (fail[0] != null) { stop = fail[0]; why = "walk"; break; }
                done = k;
                if (stop != null) break;
                int feet = sp.Feet(k);
                bool hostWall = false;
                foreach (BlockPos w in SpiralWall(sp, k))
                {
                    string r = RockOf(w);
                    if (r == null) continue;
                    if (hostRocks.Contains(r)) hostWall = true;
                    bool seen = false;
                    foreach (JToken t in rocks) if ((string)t == r) seen = true;
                    if (!seen && rocks.Count < 12) rocks.Add(r);
                }
                if (probeEvery > 0 && (feet <= probeFrom || hostWall) && (lastProbe == int.MaxValue || lastProbe - feet >= probeEvery))
                {
                    var hit = new string[1];
                    foreach (object s in NodeProbe(SpiralWall(sp, k), probes, hit, isTarget)) yield return s;
                    lastProbe = feet;
                    if (hit[0] != null) { stop = "the probe at y " + feet + " found " + hit[0] + " within " + sapi.World.Config.GetString("propickNodeSearchRadius", "6") + " blocks"; why = "node"; break; }
                }
                List<BlockPos> ore = SeenOreToStop(wanted, SpiralKeep(sp, k), stairOre, stairOreKeys);
                if (ore.Count > 0)
                {
                    foreach (BlockPos p in ore) if (oreSeen.Count < 24) oreSeen.Add(OreRow(p));
                    stop = ore.Count + " block(s) of " + (anyOre ? "ore" : string.Join("/", parts)) + " in sight";
                    why = "ore";
                    break;
                }
                if (k % 4 == 0) Progress("the stair: step " + k + ", y " + feet + "; " + dug + " blocks dug");
            }
            if (why == null) why = done >= sp.Last ? "bottom" : "n";
            if (why == "bottom" && stop == null) stop = "the stair is down to its bottom at y " + sp.Feet(done);
            var others = new List<BlockPos>();
            SeenOre(5, b => false, null, others);
            var other = new JArray();
            foreach (BlockPos p in others) if (other.Count < 12) other.Add(OreRow(p));
            res["steps"] = done;
            res["feet"] = sp.Feet(Math.Max(0, done));
            res["dug"] = dug;
            res["stop"] = stop;
            res["why"] = why;
            res["probes"] = probes;
            res["lastProbe"] = lastProbe == int.MaxValue ? (int?)null : lastProbe;
            res["ore"] = oreSeen;
            res["stairOre"] = stairOre;
            res["oreDug"] = oreDug;
            res["otherOre"] = other;
            res["rocks"] = rocks;
            res["rock"] = done >= 0 ? RockOf(sp.Cell(done, -1)) : null;      // the floor of the bottom step
            res["filled"] = filled[0];
            res["light"] = MineLight(bot.ServerPos.AsBlockPos.UpCopy());
            res["free"] = FreeSlots();
            res["carried"] = CarriedText();
            res["pos"] = Arr(bot.ServerPos.XYZ);
            job.Status = "spiral " + res.ToString(Formatting.None);
            if (done < 0) throw new TaskFail("could not open the mouth of the mine at " + P(sp.Cell(0)) + ": " + (stop ?? "?"));
        }

        /// <summary>The ground level of a column: its top natural block (−1: built over, a tree, water, unloaded).</summary>
        int GroundOf(int x, int z, out string top)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            top = null;
            int rain = ba.GetRainMapHeightAt(x, z);
            for (int y = rain; y > rain - 6 && y > 1; y--)
            {
                var p = new BlockPos(x, y, z, 0);
                if (ba.GetChunkAtBlockPos(p) == null) return -1;
                if (ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) return -1;
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (b == null || b.Id == 0) continue;
                if (b.BlockMaterial == EnumBlockMaterial.Plant || b.BlockMaterial == EnumBlockMaterial.Snow) continue;
                top = b.Code.Path;
                if (!FullCube(b) || !(MineNatural(b) || MineCover(b))) return -1;    // a tree, a building, a path
                if (b.GetBehavior<BlockBehaviorUnstableFalling>() != null) return -1;   // the mouth is no place for gravel or sand
                return y;
            }
            return -1;
        }

        IEnumerable<object> SpiralSite(JObject o)
        {
            var near = o["near"] as JArray;
            Vec3d c0 = near != null && near.Count == 3 ? new Vec3d((double)near[0], (double)near[1], (double)near[2]) : bot.ServerPos.XYZ;
            int r = Math.Max(0, Math.Min(12, o["r"] != null ? (int)o["r"] : 6));
            int bx = (int)Math.Floor(c0.X), bz = (int)Math.Floor(c0.Z);
            for (int i = 0; i < 40 && LoadArea(bx - r - 3, bz - r - 3, bx + r + 3, bz + r + 3) > 0; i++) yield return 0.25;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string why = null;
            int seen = 0;
            for (int d = 0; d <= r; d++)
            {
                JObject best = null;
                double bestScore = double.MaxValue;
                for (int dx = -d; dx <= d; dx++)
                    for (int dz = -d; dz <= d; dz++)
                    {
                        if (Math.Max(Math.Abs(dx), Math.Abs(dz)) != d) continue;
                        int cx = bx + dx, cz = bz + dz;
                        seen++;
                        var g = new int[3, 3];
                        int lo = int.MaxValue, hi = int.MinValue;
                        string bad = null, rock = null;
                        for (int ix = 0; ix < 3 && bad == null; ix++)
                            for (int iz = 0; iz < 3 && bad == null; iz++)
                            {
                                string top;
                                int y = GroundOf(cx + ix - 1, cz + iz - 1, out top);
                                if (y < 0) { bad = "no open natural ground at " + (cx + ix - 1) + " " + (cz + iz - 1) + (top != null ? " (" + top + ")" : ""); break; }
                                g[ix, iz] = y;
                                lo = Math.Min(lo, y);
                                hi = Math.Max(hi, y);
                                if (top != null && top.StartsWith("rock-")) rock = top.Substring(5);
                                string prot = MineProtected(new BlockPos(cx + ix - 1, y, cz + iz - 1, 0));
                                if (prot != null) bad = prot;
                            }
                        if (bad == null && hi - lo > 1) bad = "uneven: " + (hi - lo) + " blocks between its highest and lowest ground";
                        if (bad == null)
                            for (int ix = -2; ix <= 2 && bad == null; ix++)
                                for (int iz = -2; iz <= 2 && bad == null; iz++)
                                    for (int y = lo - 3; y <= hi + 2; y++)
                                        if (ba.GetBlock(new BlockPos(cx + ix, y, cz + iz, 0), BlockLayersAccess.Fluid).Id != 0) { bad = "water by it"; break; }
                        if (bad != null) { if (why == null) why = bad; continue; }
                        // Step 0 on the highest cell of the ring (the steps go down from there), the nearest of those to the bot.
                        int s0 = -1;
                        double sd = double.MaxValue;
                        for (int i = 0; i < 8; i++)
                        {
                            int y = g[SpiralRing[i][0] + 1, SpiralRing[i][1] + 1];
                            if (y != hi) continue;
                            double dd = HorizDist(bot.ServerPos.XYZ, new Vec3d(cx + SpiralRing[i][0] + 0.5, 0, cz + SpiralRing[i][1] + 0.5));
                            if (dd < sd) { sd = dd; s0 = i; }
                        }
                        if (s0 < 0) { if (why == null) why = "only the pillar's column is the highest"; continue; }
                        double score = (hi - lo) * 4 + HorizDist(c0, new Vec3d(cx + 0.5, 0, cz + 0.5));
                        if (score >= bestScore) continue;
                        bestScore = score;
                        best = new JObject { ["act"] = "site", ["at"] = new JArray(cx, hi + 1, cz), ["s0"] = s0, ["dir"] = 1,
                            ["ground"] = new JArray(lo, hi), ["rock"] = rock };
                    }
                if (best != null)
                {
                    job.Status = "spiral " + best.ToString(Formatting.None);
                    yield break;
                }
            }
            throw new TaskFail("no place for a stair within " + r + " m of " + P(c0) + " (" + seen + " looked at): " + (why ?? "?"));
        }

        /// <summary>
        /// Job "drift" at=[x,y,z] s0= dir= (the stair) k=step | from=[x,y,z] (a cell of a gallery the bot stands in)
        /// side=north|east|south|west [slope=-1|0|1] [len=8] [probe=6] [ore=] [tag=]: a gallery out of step k at its level
        /// (three high), or out of a gallery cell; slope -1 a block lower every cell (a decline, four high), +1 a block higher (an
        /// incline) — a disc of ore lies flat, so a probe that finds it near but no face shows it is followed down and up, as a
        /// player does. On from where it was left; the probe in the face ahead every probe cells. Stops at ore in sight (not the
        /// stair's own, told as stairOre), a probe that finds the ore asked for, a full bag, water, a hazard.
        /// </summary>
        IEnumerable<object> DriftSkill(JObject o)
        {
            Spiral sp = SpiralOf(o);
            for (int i = 0; i < 40 && LoadArea(sp.Cx - 48, sp.Cz - 48, sp.Cx + 48, sp.Cz + 48) > 0; i++) yield return 0.25;
            int done = SpiralDone(sp);
            string side = ((string)o["side"] ?? "").ToLowerInvariant();
            BlockFacing face = side.StartsWith("n") ? BlockFacing.NORTH : side.StartsWith("e") ? BlockFacing.EAST
                : side.StartsWith("s") ? BlockFacing.SOUTH : side.StartsWith("w") ? BlockFacing.WEST : null;
            if (face == null) throw new TaskFail("side=north|east|south|west: which way the gallery goes");
            int fx = face.Normali.X, fz = face.Normali.Z;
            int slope = Math.Max(-1, Math.Min(1, o["slope"] != null ? (int)o["slope"] : 0));
            int room = slope == 0 ? DriftRoom : SpiralRoom;
            int k = o["k"] != null ? (int)o["k"] : -1;
            BlockPos origin;
            var fromArg = o["from"] as JArray;
            if (fromArg != null && fromArg.Count == 3) origin = new BlockPos((int)fromArg[0], (int)fromArg[1], (int)fromArg[2], 0);
            else
            {
                if (k < 1 || k > done) throw new TaskFail("k= a step of the stair dug so far (1.." + done + "), or from=[x,y,z] a gallery cell");
                origin = sp.Cell(k);
            }
            if (sp.Inside(origin.X + fx, origin.Z + fz) && origin.Y >= sp.Bottom - 2) throw new TaskFail("the " + side + " side of " + P(origin) + " is the stair itself; a gallery goes out of it");
            int len = Math.Max(1, Math.Min(40, o["len"] != null ? (int)o["len"] : 8));
            int probeEvery = Math.Max(0, Math.Min(16, o["probe"] != null ? (int)o["probe"] : 0));
            bool anyOre;
            List<string> parts = OreParts((string)o["ore"] ?? "any", out anyOre);
            System.Func<Block, bool> wanted = OreBlock(parts, anyOre);
            var partSet = new HashSet<string>(parts);
            System.Func<string, bool> isTarget = ore => ore != null && (anyOre || partSet.Contains(ore));
            string forPlayer = ForPlayer(o);
            int feet = origin.Y;
            System.Func<int, BlockPos> cell = i => new BlockPos(origin.X + fx * i, feet + slope * i, origin.Z + fz * i, 0);
            System.Func<int, bool> open = i =>
            {
                for (int dy = 0; dy < room; dy++) if (!MineOpen(cell(i).Add(0, dy, 0))) return false;
                return FullCube(sapi.World.BlockAccessor.GetBlock(cell(i).Down(), BlockLayersAccess.Solid));
            };
            int have = 0;
            while (have < 40 && open(have + 1)) have++;
            var fail = new string[1];
            var res = sp.Json();
            res["act"] = "drift";
            res["k"] = k;
            res["side"] = face.Code;
            res["slope"] = slope;
            res["from"] = new JArray(origin.X, origin.Y, origin.Z);
            res["tag"] = (string)o["tag"];
            var probes = new JArray();
            var oreSeen = new JArray();
            var oreDug = new JArray();
            var stairOre = new JArray();
            var stairOreKeys = new HashSet<long>();
            var filled = new int[1];
            int dug = 0, startHave = have;
            string stop = null, why = null;
            System.Func<BlockPos, bool> keep = SpiralKeep(sp, done);
            int ylo = Math.Min(feet, feet + slope * len) - 2, yhi = Math.Max(feet, feet + slope * len) + 4;
            System.Func<EntityItem, bool> inGallery = ei =>
            {
                double along = (ei.ServerPos.X - origin.X - 0.5) * fx + (ei.ServerPos.Z - origin.Z - 0.5) * fz;
                double across = Math.Abs((ei.ServerPos.X - origin.X - 0.5) * fz) + Math.Abs((ei.ServerPos.Z - origin.Z - 0.5) * fx);
                return along >= -1.5 && along <= len + 1.5 && across <= 1.6 && ei.ServerPos.Y >= ylo && ei.ServerPos.Y <= yhi;
            };
            var taken = new HashSet<long>();
            foreach (EntityItem ei in GroundItems(MidOf(cell(Math.Max(1, have))), 10, Matcher("all")))
                if (!MineDrop(ei.Itemstack)) taken.Add(ei.EntityId);
            BlockPos face0 = cell(have);
            if (HorizDist(bot.ServerPos.XYZ, MidOf(face0)) <= 1.2 && Math.Abs(bot.ServerPos.Y - face0.Y) < 0.7)
            {
                // already at the face
            }
            else
            {
                if (fromArg == null || HorizDist(bot.ServerPos.XYZ, MidOf(origin)) > 48 || Math.Abs(bot.ServerPos.Y - origin.Y) > 8)
                {
                    int level = k;
                    if (level < 1)
                        for (int j = 1; j <= done; j++) if (sp.Feet(j) == origin.Y) { level = j; break; }
                    if (level >= 1 && level <= done)
                    {
                        foreach (object s in SpiralGo(sp, level, done, fail)) yield return s;
                        if (fail[0] != null) throw new TaskFail(fail[0]);
                    }
                }
                Progress("along the gallery to its face, " + have + " cells out of " + P(origin));
                var back = new string[1];
                foreach (object s in MineReturn(new Vec3d(face0.X + 0.5, face0.Y, face0.Z + 0.5), keep, back)) yield return s;
                if (back[0] != null) throw new TaskFail("cannot get to the gallery's face at " + P(face0) + ": " + back[0]);
            }
            for (int i = have + 1; i <= len && stop == null; i++)
            {
                string risk = MineBodyRisk();
                if (risk != null) { stop = risk; why = "risk"; break; }
                if (FreeSlots() < 3) { stop = "my bag is full: three free places are kept for what a cell gives"; why = "bag"; break; }
                HoldTorch();
                var cells = new List<BlockPos>();
                for (int dy = room - 1; dy >= 0; dy--) cells.Add(cell(i).Add(0, dy, 0));
                var cut = new string[2];
                var count = new int[1];
                foreach (object s in DigCells(cells, forPlayer, keep, cut, count, oreDug)) yield return s;
                dug += count[0];
                if (cut[0] != null) { stop = cut[0]; why = cut[1] ?? "blocked"; break; }
                var floor = new string[1];
                foreach (object s in FloorUnder(cell(i), floor, filled)) yield return s;
                if (floor[0] != null) { stop = floor[0]; why = "floor"; break; }
                string wet = FluidNear(cell(i), room - 1);
                if (wet != null) { stop = wet + " by the gallery"; why = "water"; break; }
                var swept = new string[2];
                foreach (object s in SweepMine(taken, MidOf(cell(i)), 8, inGallery, swept)) yield return s;
                if (swept[1] != null) { stop = swept[1]; why = "bag"; }
                BlockPos ci = cell(i);
                Vec3d to = new Vec3d(ci.X + 0.5, ci.Y, ci.Z + 0.5);
                string walkWhy = null;
                IEnumerator<object> walk = WalkTo(to, 0.25, 12).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        walkWhy = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                for (int w = 0; w < 10 && !bot.OnGround; w++) yield return 0.1;
                if (HorizDist(bot.ServerPos.XYZ, to) > 0.8 || Math.Abs(bot.ServerPos.Y - ci.Y) > 0.5)
                {
                    stop = "could not step into the gallery's cell " + P(ci) + (walkWhy != null ? ": " + walkWhy : "");
                    why = "walk";
                    break;
                }
                have = i;
                if (stop != null) break;
                if (probeEvery > 0 && i % probeEvery == 0)
                {
                    var hit = new string[1];
                    var ahead = new List<BlockPos> { cell(i + 1).Add(0, 1, 0), cell(i + 1) };
                    foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                        if (f != face && f != face.Opposite) ahead.Add(cell(i).AddCopy(f).Add(0, 1, 0));
                    foreach (object s in NodeProbe(ahead, probes, hit, isTarget)) yield return s;
                    if (probes.Count > 0) probes[probes.Count - 1]["cell"] = i;
                    if (hit[0] != null) { stop = "the probe " + i + " cells out found " + hit[0]; why = "node"; break; }
                }
                List<BlockPos> ore = SeenOreToStop(wanted, keep, stairOre, stairOreKeys);
                if (ore.Count > 0)
                {
                    foreach (BlockPos p in ore) if (oreSeen.Count < 24) oreSeen.Add(OreRow(p));
                    stop = ore.Count + " block(s) of " + (anyOre ? "ore" : string.Join("/", parts)) + " in sight";
                    why = "ore";
                    break;
                }
            }
            if (why == null) why = "len";
            res["cells"] = have;
            res["end"] = new JArray(cell(have).X, cell(have).Y, cell(have).Z);
            res["dug"] = dug;
            res["stop"] = stop;
            res["why"] = why;
            res["probes"] = probes;
            res["ore"] = oreSeen;
            res["stairOre"] = stairOre;
            res["oreDug"] = oreDug;
            res["filled"] = filled[0];
            res["free"] = FreeSlots();
            res["carried"] = CarriedText();
            res["pos"] = Arr(bot.ServerPos.XYZ);
            job.Status = "drift " + res.ToString(Formatting.None);
            if (have == startHave && dug == 0 && why != "ore" && why != "node" && stop != null) throw new TaskFail("the gallery " + face.Code + " out of " + P(origin) + " goes no further: " + stop);
        }

        /// <summary>
        /// Job "vein" [what=coal|copper|nativecopper|any] [act=look] [r=8] [n=96] [access=8] [at= s0= dir=: the stair, kept]:
        /// every block of that ore in sight round the bot, the nearest first, a fresh look after each; one out of reach gets a
        /// way broken to it through a little rock (access blocks at most) at the bot's level; all that falls is picked up.
        /// act=look only tells what ore is in sight (how much, where, in reach or not). For e286/e288 (18.10: «а
        /// если к выпавшим блокам нельзя добраться — камня чуть-чуть поломать… для доступности нпс к жиле»).
        /// </summary>
        IEnumerable<object> VeinSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string act = ((string)o["act"] ?? "dig").ToLowerInvariant();
            bool anyOre;
            List<string> parts = OreParts((string)o["what"] ?? (string)o["ore"] ?? "any", out anyOre);
            System.Func<Block, bool> wanted = OreBlock(parts, anyOre);
            string label = anyOre ? "ore" : string.Join("/", parts);
            int r = Math.Max(2, Math.Min(10, o["r"] != null ? (int)o["r"] : 8));
            int n = Math.Max(1, Math.Min(256, o["n"] != null ? (int)o["n"] : 96));
            int access = Math.Max(0, Math.Min(16, o["access"] != null ? (int)o["access"] : 8));
            string forPlayer = ForPlayer(o);
            Vec3d home = bot.ServerPos.XYZ.Clone();
            int hx = (int)Math.Floor(home.X), hz = (int)Math.Floor(home.Z);
            // Not deeper than `down` below where it began: the ore lower than that only from where it is hit without going
            // down — a seam followed down a cave leaves the body where no way leads back (19.10 17:47 e377: Клод's coal from
            // y 94, down to 91, 88, then a fall to 80; back «could not dig … can't see it», out only by the overseer's unstuck).
            int down = Math.Max(1, Math.Min(16, o["down"] != null ? (int)o["down"] : VeinDown));
            int floorY = (int)Math.Floor(home.Y + 0.01) - down;
            for (int i = 0; i < 40 && LoadArea(hx - r - 4, hz - r - 4, hx + r + 4, hz + r + 4) > 0; i++) yield return 0.25;
            System.Func<BlockPos, bool> keep = p => false;
            if (o["at"] != null)
            {
                Spiral sp = SpiralOf(o);
                keep = SpiralKeep(sp, SpiralDone(sp));
            }
            var skip = new HashSet<long>();
            var res = new JObject { ["act"] = act, ["what"] = label, ["r"] = r };
            if (act == "look")
            {
                var others = new List<BlockPos>();
                List<BlockPos> seen = SeenOre(r, wanted, skip, others);
                var counts = new JObject();
                var rows = new JArray();
                int reach = 0;
                foreach (BlockPos p in seen)
                {
                    string code = ba.GetBlock(p, BlockLayersAccess.Solid).Code.Path;
                    counts[code] = (counts[code] != null ? (int)counts[code] : 0) + 1;
                    bool canHit = CanHit(p);
                    if (canHit) reach++;
                    if (rows.Count < 16) rows.Add(new JObject { ["code"] = code, ["pos"] = new JArray(p.X, p.Y, p.Z), ["reach"] = canHit });
                }
                var otherCounts = new JObject();
                foreach (BlockPos p in others)
                {
                    string code = ba.GetBlock(p, BlockLayersAccess.Solid).Code.Path;
                    otherCounts[code] = (otherCounts[code] != null ? (int)otherCounts[code] : 0) + 1;
                }
                res["seen"] = seen.Count;
                res["inReach"] = reach;
                res["counts"] = counts;
                res["nearest"] = rows;
                res["other"] = otherCounts;
                res["light"] = MineLight(bot.ServerPos.AsBlockPos.UpCopy());
                job.Status = "vein " + res.ToString(Formatting.None);
                yield break;
            }
            if (act != "dig") throw new TaskFail("vein act=dig|look");
            Dictionary<string, int> before = Carried();
            var taken = new HashSet<long>();
            foreach (EntityItem ei in GroundItems(home, r + 6, Matcher("all")))
                if (!MineDrop(ei.Itemstack)) taken.Add(ei.EntityId);       // the miner's own stones and ore lying about are taken too
            System.Func<EntityItem, bool> inArea = ei => ei.ServerPos.XYZ.DistanceTo(home) <= r + 5;
            var mined = new JObject();
            var skipped = new JObject();
            System.Action<string> note = w =>
            {
                // One line per kind of reason, not per block: the place goes ("ore-… at 512116 95 511905 needs a pickaxe of tier 3").
                string k = w;
                int at = k.IndexOf(" at ", StringComparison.Ordinal);
                if (at >= 0)
                {
                    int end = at + 4, spaces = 0;
                    while (end < k.Length && (char.IsDigit(k[end]) || k[end] == '-' || (k[end] == ' ' && spaces++ < 2))) end++;
                    k = k.Substring(0, at) + k.Substring(end).TrimEnd();
                }
                if (k.Length > 90) k = k.Substring(0, 90);
                skipped[k] = (skipped[k] != null ? (int)skipped[k] : 0) + 1;
            };
            int total = 0, broke = 0, sinceSweep = 0, cut = 0, sealedN = 0, sealNeed = 0;
            var sealTried = new HashSet<long>();       // ore blocks whose water was sealed once (SealFluid)
            bool lookedBack = false;
            // Out of reach or out of sight from here: left until another block is taken (then it may be got at), three times at most.
            var soft = new HashSet<long>();
            var misses = new Dictionary<long, int>();
            System.Action<BlockPos> softSkip = p =>
            {
                long key = Key(p);
                int m;
                misses.TryGetValue(key, out m);
                misses[key] = ++m;
                skip.Add(key);
                if (m < 3) soft.Add(key);
            };
            string stop = null;
            var swept = new string[2];
            for (int guard = 0; guard < n * 6 + 20 && total < n && stop == null; guard++)
            {
                string risk = MineBodyRisk();
                if (risk != null) { stop = risk; break; }
                if (FreeSlots() < 2)
                {
                    foreach (object s in SweepMine(taken, home, r + 6, inArea, swept, keep)) yield return s;
                    if (FreeSlots() < 2) { stop = "my bag is full"; break; }
                }
                HoldTorch();
                if (bot.ServerPos.Y < floorY - 0.5) { stop = "got further down than " + down + " below where I began"; break; }
                List<BlockPos> seen = SeenOre(r, wanted, skip, null);
                seen.RemoveAll(p => home.DistanceTo(MidOf(p)) > r + 4);
                seen.RemoveAll(p =>
                {
                    if (p.Y >= floorY - 1 || CanHit(p)) return false;
                    skip.Add(Key(p));
                    note("deeper than " + down + " below where I began (a stair down to it first: descend, spiral; or vein down=)");
                    return true;
                });
                if (seen.Count == 0)
                {
                    // What is seen from where the seam took the bot is not all: once more from where the work began (the
                    // ore round it out of this look's range from down a seam — sandbox, e339).
                    if (!lookedBack && (HorizDist(bot.ServerPos.XYZ, home) > 2 || Math.Abs(bot.ServerPos.Y - home.Y) > 1.5))
                    {
                        lookedBack = true;
                        var back0 = new string[1];
                        foreach (object s in MineReturn(home, keep, back0)) yield return s;
                        if (back0[0] == null) continue;
                    }
                    break;
                }
                // As a player takes a seam: what he can hit from where he stands first, then what he can walk up to in the
                // pocket he is in, and only then a way cut to the rest — not one walk after another where no way leads (19.10
                // e339: Нарам in a gallery a block wide, «no way there even with steps» and «caught on the way» every 2–5 s,
                // 13 blocks of the seam left «no path»).
                BlockPos t = seen.Find(p => CanHit(p));
                BlockPos from = null;
                List<BlockPos> pocket = null;
                if (t == null)
                {
                    pocket = PocketCells(r + 3, 600);
                    pocket.RemoveAll(c => c.Y < floorY);         // (no walking down the cave past the floor of the work)
                    foreach (BlockPos p in seen)
                    {
                        from = HitFrom(pocket, p);
                        if (from != null) { t = p; break; }
                    }
                }
                if (t == null)
                {
                    // To be cut to: from the place of the pocket nearest it (the gallery walked first, not cut along).
                    t = seen[0];
                    Vec3d tm = MidOf(t);
                    double bd = double.MaxValue;
                    foreach (BlockPos c in pocket)
                    {
                        double d = tm.SquareDistanceTo(c.X + 0.5, c.Y + 1, c.Z + 0.5);
                        if (d < bd - 0.01) { bd = d; from = c; }
                    }
                    if (from != null && from.Equals(BodyFeet())) from = null;
                }
                Block tb = ba.GetBlock(t, BlockLayersAccess.Solid);
                string code = tb.Code.Path;
                string no = keep(t) ? "holds the stair up" : null;
                if (no == null)
                {
                    string w = DigRefusal(t, tb, null, null, forPlayer);
                    if (w != null) no = w.Length > 0 ? w : "not mine to dig";
                }
                if (no == null) no = TooHard(new List<BlockPos> { t }) ?? MineHazard(t, true);
                if (no == FluidBoundary && sealTried.Add(Key(t)))
                {
                    // Water by the ore (a cave's flow over a seam): sealed with blocks from the bag, as a player does, and
                    // the guard asked again — the guard stays as it was, the sealing makes the edge safe («Брод» №28, 01.11:
                    // Велимир's cassiterite at y 65 under a cave's running water, 11 blocks «unsafe fluid boundary»).
                    var sealWhy = new string[1];
                    var sealPut = new int[1];
                    foreach (object s in SealFluid(t, sealWhy, sealPut)) yield return s;
                    sealedN += sealPut[0];
                    if (sealWhy[0] != null)
                    {
                        if (sealWhy[0].StartsWith(SealShort)) sealNeed = Math.Max(sealNeed, SealCount(t));
                        note(sealWhy[0]);
                        skip.Add(Key(t));
                        continue;
                    }
                    no = MineHazard(t, true);
                }
                if (no != null) { skip.Add(Key(t)); note(no); continue; }
                var outcome = new string[2];
                BlockPos target = t;
                System.Func<string> g = () => MineBodyRisk() ?? MineHazard(target, true);
                bool pocketWay = false;
                if (!CanHit(t) && from != null)
                {
                    // Only a way the pathfinder sees: with none, a walk goes straight or by a way of its own along the pocket's
                    // edges — down a seam's old hole (19.10 e377, the sandbox the same: «no path found …, walking straight»,
                    // «a way on foot I found myself, 18 cells», y 91 → 80). Then a way is cut at its own level, below.
                    pocketWay = PathExists(bot.ServerPos.XYZ, new Vec3d(from.X + 0.5, from.Y, from.Z + 0.5), 0);
                    yield return null;
                }
                if (pocketWay)
                {
                    // To the place in the pocket it is hit from: a way the pocket has, so no walking straight into the rock.
                    IEnumerator<object> walk = WalkTo(new Vec3d(from.X + 0.5, from.Y, from.Z + 0.5), 0.3, 20).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            break;
                        }
                        yield return walk.Current;
                    }
                }
                string wayWhy = null;
                if (!CanHit(t))
                {
                    // Out of reach from all the pocket: a way cut to it from where the bot stands, a step at a time, three
                    // blocks high and floored (the seam's ore on the way taken with it).
                    var codes = new Dictionary<long, string>();
                    foreach (BlockPos p in seen) codes[Key(p)] = ba.GetBlock(p, BlockLayersAccess.Solid).Code.Path;
                    BlockPos goal = Beside(t);
                    var moved = new int[1];
                    Progress("a way cut to " + code + " at " + P(t) + " (no place to hit it from in reach), towards " + P(goal));
                    for (int way = 0; way < access && !CanHit(t); way++)
                    {
                        var cutWhy = new string[1];
                        int was = moved[0];
                        foreach (object s in DigToward(goal, keep, 1, moved, cutWhy)) yield return s;
                        if (moved[0] == was) { wayWhy = "no way cut to it" + (cutWhy[0] != null ? ": " + cutWhy[0] : ""); break; }
                        cut++;
                        string risk2 = MineBodyRisk();
                        if (risk2 != null) { stop = risk2; break; }
                    }
                    foreach (BlockPos p in seen)
                    {
                        if (p.Equals(t) || !MineOpen(p)) continue;
                        string c2 = codes[Key(p)];
                        total++;
                        mined[c2] = (mined[c2] != null ? (int)mined[c2] : 0) + 1;
                    }
                    if (stop != null) break;
                }
                if (CanHit(t))
                {
                    EquipFor(tb);
                    foreach (object s in DigBlock(t, outcome, g)) yield return s;
                    if (outcome[1] != null) { stop = outcome[1]; break; }
                    if (outcome[0] != null && outcome[0].StartsWith("someone stands") && FeetOnBlock(t, bot.ServerPos.XYZ) && MiningFootingOccupied(t, true) == false
                        && OpenUnder(t, 3) >= 3)
                        outcome[0] = "under my feet with a drop of 3 or more under it";
                    else if (outcome[0] != null && outcome[0].StartsWith("someone stands") && FeetOnBlock(t, bot.ServerPos.XYZ) && MiningFootingOccupied(t, true) == false)
                    {
                        // On it with no place beside to stand (a seam going straight down, a hole a block wide): dug from
                        // where the bot stands, a block down, as a player digs the ore under his feet.
                        outcome = new string[2];
                        foreach (object s in DigBlock(t, outcome, g, true)) yield return s;
                        if (outcome[1] != null) { stop = outcome[1]; break; }
                    }
                }
                else outcome[0] = wayWhy ?? (InSight(t) ? "out of reach" : "can't see it from where I stand");
                if (ba.GetBlock(t, BlockLayersAccess.Solid).Id != 0)
                {
                    // Hit from where it stands and not taken (someone on it, say): later. No way to it at all: not again.
                    if (CanHit(t)) softSkip(t);
                    else
                    {
                        skip.Add(Key(t));
                        Progress("left " + code + " at " + P(t) + ": " + (outcome[0] ?? "not dug"));
                    }
                    note(outcome[0] ?? "not dug");
                    continue;
                }
                // A block taken opens new faces and places to stand: the ones out of reach or sight so far are tried again.
                foreach (long key in soft) skip.Remove(key);
                soft.Clear();
                lookedBack = false;
                total++;
                mined[code] = (mined[code] != null ? (int)mined[code] : 0) + 1;
                // At the level one stands on: the block over it too, a room two high to step into and see on from (a seam
                // taken block by block leaves pockets a block high the body does not fit — 18.10 sandbox, copper at y 60).
                int feetY = (int)Math.Floor(bot.ServerPos.Y + 0.01);
                if (t.Y == feetY)
                {
                    BlockPos h = t.UpCopy();
                    Block hb = ba.GetBlock(h, BlockLayersAccess.Solid);
                    if (FullCube(hb) && (MineNatural(hb) || MineCover(hb)) && !keep(h) && DigRefusal(h, hb, null, null, forPlayer) == null
                        && TooHard(new List<BlockPos> { h }) == null && MineHazard(h, true) == null)
                    {
                        bool headOre = wanted(hb);
                        string headCode = hb.Code.Path;
                        var o3 = new string[2];
                        BlockPos hp = h;
                        System.Func<string> g3 = () => MineBodyRisk() ?? MineHazard(hp, true);
                        EquipFor(hb);
                        foreach (object s in DigBlock(h, o3, g3)) yield return s;
                        if (o3[1] != null) { stop = o3[1]; break; }
                        if (ba.GetBlock(h, BlockLayersAccess.Solid).Id == 0)
                        {
                            if (headOre) { total++; mined[headCode] = (mined[headCode] != null ? (int)mined[headCode] : 0) + 1; }
                            else broke++;
                        }
                    }
                }
                if (++sinceSweep >= 8)
                {
                    sinceSweep = 0;
                    foreach (object s in SweepMine(taken, home, r + 6, inArea, swept, keep)) yield return s;
                    if (swept[1] != null) { stop = swept[1]; break; }
                }
                if (total % 4 == 0) Progress("the vein: " + total + " block(s) of " + label + " so far" + (broke > 0 ? ", " + broke + " of rock broken to get at it" : ""));
            }
            if (stop != "my bag is full")
            {
                foreach (object s in SweepMine(taken, home, r + 6, inArea, swept, keep)) yield return s;
                if (swept[1] != null && stop == null) stop = swept[1];
            }
            int left = SeenOre(r, wanted, null, null).Count;
            // Back where the work began (the gallery's face, the stair): a seam followed down leaves the body in a pocket the
            // next work cannot walk out of (19.10 e339).
            var back = new string[1];
            if (HorizDist(bot.ServerPos.XYZ, home) > 0.8 || Math.Abs(bot.ServerPos.Y - home.Y) >= 0.6)
                foreach (object s in MineReturn(home, keep, back)) yield return s;
            if (back[0] != null)
            {
                // No way back to where it began: out as `unstuck` gets out (a walk out of the cave, up a shaft, a stair dug
                // up) — not left in the pit for the overseer to fetch (e377).
                string outWhy = null;
                string status = job.Status;
                IEnumerator<object> outOf = UnstuckSkill(new JObject()).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!outOf.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        outWhy = f.Message;
                        break;
                    }
                    yield return outOf.Current;
                }
                back[0] += outWhy != null ? "; and no way out: " + Clip(outWhy, 160) : "; got out: " + Clip(job.Status, 160);
                job.Status = status;
                res["back"] = back[0];
            }
            res["mined"] = mined;
            res["total"] = total;
            res["broke"] = broke;
            res["sealed"] = sealedN;
            if (sealNeed > 0) res["sealNeed"] = sealNeed;
            res["cut"] = cut;
            res["skipped"] = skipped;
            res["left"] = left;
            res["stop"] = stop;
            res["got"] = Gained(before);
            res["notTaken"] = swept[0];
            res["free"] = FreeSlots();
            res["carried"] = CarriedText();
            res["pos"] = Arr(bot.ServerPos.XYZ);
            if (total == 0 && stop == null)
                throw new TaskFail("no " + label + " I can get at in sight within " + r + " m" + (skipped.Count > 0 ? " (" + skipped.ToString(Formatting.None) + ")" : "")
                    + ": look round from another place (vein act=look), dig on (drift), or probe (minesample mode=node)");
            job.Status = "vein " + res.ToString(Formatting.None);
        }
    }
}
