using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Digging to a plan: Claude looks at the rock with scan, works out which blocks make the shape (a tunnel,
    /// stairs, a room, a vein in a wall) and in what order, and dig takes them out one by one like a player
    /// (DigBlock in Mining.cs). New shapes need no new code in the game.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static int[] BoxArg(JObject o, string name)
        {
            var a = o[name] as JArray;
            if (a == null || a.Count < 6) return null;
            int x1 = (int)a[0], y1 = (int)a[1], z1 = (int)a[2], x2 = (int)a[3], y2 = (int)a[4], z2 = (int)a[5];
            return new[] { Math.Min(x1, x2), Math.Min(y1, y2), Math.Min(z1, z2), Math.Max(x1, x2), Math.Max(y1, y2), Math.Max(z1, z2) };
        }

        /// <summary>
        /// The blocks of a box layer by layer from the top, one letter per kind of block with a legend ('.' air,
        /// '~' water, '@' the bot's feet, 'P' a player's feet): how Claude sees under ground before planning a dig.
        /// box=[x1,y1,z1,x2,y2,z2], at most 4096 blocks.
        /// </summary>
        string ScanOrder(JObject o)
        {
            int[] b = BoxArg(o, "box");
            if (b == null) throw new TaskFail("box=[x1,y1,z1,x2,y2,z2]");
            long count = (long)(b[3] - b[0] + 1) * (b[4] - b[1] + 1) * (b[5] - b[2] + 1);
            if (count > 4096) throw new TaskFail("the box has " + count + " blocks, at most 4096");
            // An unloaded chunk reads as air: say so instead (and load it) rather than show an empty world.
            if (LoadArea(b[0], b[2], b[3], b[5]) > 0) throw new TaskFail("that place is not loaded (no one is near it): loading it now, scan again in a few seconds");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            const string pool = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOQRSTUVWXYZ0123456789";     // no P: players
            var letters = new Dictionary<string, char>();
            var legend = new List<string>();
            var feet = new Dictionary<long, char>();
            if (bot != null) feet[Key(bot.ServerPos.AsBlockPos)] = '@';
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (p.Entity != null) feet[Key(p.Entity.ServerPos.AsBlockPos)] = 'P';
            }
            var sb = new StringBuilder();
            sb.Append("columns x ").Append(b[0]).Append("..").Append(b[3]).Append(" west to east, rows z ")
                .Append(b[2]).Append("..").Append(b[5]).Append(" north to south\n");
            var pos = new BlockPos(0, 0, 0, 0);
            for (int y = b[4]; y >= b[1]; y--)
            {
                sb.Append("y=").Append(y).Append('\n');
                for (int z = b[2]; z <= b[5]; z++)
                {
                    sb.Append("  ");
                    for (int x = b[0]; x <= b[3]; x++)
                    {
                        pos.Set(x, y, z);
                        char c;
                        if (feet.TryGetValue(Key(pos), out c))
                        {
                            sb.Append(c);
                            continue;
                        }
                        Block solid = ba.GetBlock(pos, BlockLayersAccess.Solid);
                        if (solid == null || solid.Id == 0)
                        {
                            Block fluid = ba.GetBlock(pos, BlockLayersAccess.Fluid);
                            sb.Append(fluid != null && fluid.Id != 0 ? '~' : '.');
                            continue;
                        }
                        string code = solid.Code.ToShortString();
                        if (!letters.TryGetValue(code, out c))
                        {
                            c = letters.Count < pool.Length ? pool[letters.Count] : '?';
                            letters[code] = c;
                            legend.Add(c + " " + code);
                        }
                        sb.Append(c);
                    }
                    sb.Append('\n');
                }
            }
            sb.Append("legend: . air, ~ water, @ me, P player; ").Append(string.Join(", ", legend.ToArray()));
            return sb.ToString();
        }

        /// <summary>
        /// Why a planned block stays: "" when it is simply not of the kind asked (only=...) or kept (keep=...),
        /// a reason when it must not be dug (a chest or a door, a claim, reinforcement, the mantle), null to dig.
        /// </summary>
        string DigRefusal(BlockPos p, Block b, System.Func<Block, bool> only, System.Func<Block, bool> keep, string forPlayer, bool takedown = false, bool garden = false, bool store = false)
        {
            if (only != null && !only(b)) return "";
            if (keep != null && keep(b)) return "";
            if (garden)
            {
                string path = b.Code == null ? "" : b.Code.Path;
                if (!path.StartsWith("soil-") && !path.StartsWith("forestfloor-") && !path.StartsWith("farmland-"))
                    return "garden digging only accepts soil, forest floor or empty farmland";
                Block above = sapi.World.BlockAccessor.GetBlock(p.UpCopy(), BlockLayersAccess.Solid);
                string top = above.Code == null ? "" : above.Code.Path;
                if (above.Id != 0 && !top.StartsWith("tallgrass-") && !top.StartsWith("fern-") && !top.StartsWith("snowlayer-"))
                    return "garden soil supports a plant or another block at " + P(p);
            }
            // A block entity that only turns the block into another in time (cut reeds growing back) holds nothing.
            // takedown: a building taken apart to be built again — its door, bed and piles of firewood come down too
            // (the game drops them as things); never a chest, a vessel or anything else that keeps things.
            // (a wild beehive is broken for its honeycomb, as a player does — its entity only spreads the bees: 21.10 lab,
            // Тимофей and Никита at a hive with smoke and a knife, and nothing the body could do; a skep only once its combs
            // are ready — broken then, the game drops the combs and some reed tops, and the colony goes: e349)
            if (b is BlockSkep && b.EntityClass != null)
            {
                var hive = sapi.World.BlockAccessor.GetBlockEntity(p) as BlockEntityBeehive;
                if (hive == null || !hive.Harvestable)
                    return b.Code.ToShortString() + " at " + P(p) + ": no honeycomb in it yet (the bees fill a skep in some warm days with flowers round it)";
            }
            else if (store && sapi.World.BlockAccessor.GetBlockEntity(p) is BlockEntityContainer box)
            {
                // store=true: an empty store (a basket, a chest, a vessel) taken up to be set elsewhere, as a player breaks his
                // empty basket and carries it (27.10 Железный Брод: the basket store №4 in the cellar's doorway). Never one
                // with anything in it: the game would spread its things on the ground.
                int held = 0;
                foreach (ItemSlot slot in box.Inventory) if (!slot.Empty) held++;
                if (held > 0) return b.Code.ToShortString() + " at " + P(p) + " is not empty (how much is in it is seen by opening it): empty it first";
            }
            else if (b.EntityClass != null && b.EntityClass != "Transient" && !(takedown && TakenDown(b))
                && !(b.Code != null && b.Code.Path.StartsWith("wildbeehive"))
                // an empty tool mould on the ground is picked up as a player breaks it (07.11 «Брод» №38: one lay in the
                // way out of the hearth's corner and the residents burnt behind it); one with metal in it stays
                && !(sapi.World.BlockAccessor.GetBlockEntity(p) is BlockEntityToolMold mold && mold.FillLevel <= 0)
                // a bucket, a jug or a bowl set on the floor is taken up by a hit, as a player does: the game drops it
                // with what is in it (BlockContainer.OnBlockBroken → OnPickBlock keeps the contents). 10.11: Аве
                // «не могу его поднять: игра не даёт его сломать» at a bucket by the pens. A barrel or a chest stays.
                && !(b is BlockLiquidContainerTopOpened)
                // an empty trough (a container one does not open, BlockEntityTrough) is broken and picked up as a player
                // does: the game drops the trough itself. 23.11 «Проба» e272: Ярополк's empty trough in the pit by the hen
                // house, dug with and without pickup — «ok», and it stood there. One with feed in it the guard keeps (the
                // game would spill the feed); a chest or a basket is a store: store=true takes an empty one up.
                && !EmptyThing(p)
                // a bush with berries or a sapling in the way is broken and gone past, as a player does (14.11 Зарево e81: a wild
                // cranberry bush in the wall line of the copied house — «holds things or works», one block not laid; a bush holds
                // nothing, its entity only grows the berries; the game drops what a hit on it gives)
                && !ClearablePlant(b)
                && !(garden && b.EntityClass == "Farmland" && b.Code.Path.StartsWith("farmland-")))
                // 15.10 Михаил: told to carry the anvil under the helve hammer, he dug at it twice and gave up.
                return b.Code.ToShortString() + " at " + P(p) + " holds things or works (a chest, a door...)"
                    + (RelocatableStation(b) ? "; an empty anvil or bellows is moved by relocate from=x,y,z to=x,y,z (or helve=<hammer base>)"
                       : EmptyStore(p) ? "; it is an empty store: dig with store=true takes it up whole, to be set elsewhere" : "");
            if (b.BlockMaterial == EnumBlockMaterial.Mantle) return "the mantle cannot be dug";
            // The one guard every dig passes (BreakGuard.cs), asked for the plan too: a refused cell is named and left at
            // once, not walked at (an empty store taken up to be set elsewhere is the bot's own move: store=true).
            return WorkBlocked(p, forPlayer) ?? BreakRefusal(p, StoreTakenUp(p, store), forPlayer);
        }

        /// <summary>The reason a plan's dig breaks a block for: an empty store taken up whole (store=true) is the bot's own
        /// move, the rest is work.</summary>
        BreakWhy StoreTakenUp(BlockPos p, bool store) =>
            store && sapi.World.BlockAccessor.GetBlockEntity(p) is BlockEntityContainer ? BreakWhy.Own : BreakWhy.Work;

        /// <summary>
        /// The first block of a plan too hard for the tools the bot carries (its tier over the best of the right kind in
        /// the hand and the bag), as "log-placed-pine-ud needs an axe of tier 1"; null when all of it can be dug.
        /// </summary>
        string TooHard(List<BlockPos> plan)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockPos p in plan)
            {
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (b == null || b.Id == 0 || b.RequiredMiningTier <= 0) continue;
                EnumTool? kind = ToolFor(b);
                int best = 0;
                if (kind != null)
                {
                    ItemSlot hand = bot.RightHandItemSlot;
                    if (!hand.Empty && IsToolOf(hand.Itemstack, kind.Value)) best = hand.Itemstack.Collectible.ToolTier;
                    for (int i = 0; i < bag.Count; i++)
                    {
                        if (!bag[i].Empty && IsToolOf(bag[i].Itemstack, kind.Value)) best = Math.Max(best, bag[i].Itemstack.Collectible.ToolTier);
                    }
                }
                if (b.RequiredMiningTier > best)
                {
                    return b.Code.ToShortString() + " at " + P(p) + " needs " + (kind != null ? "a " + kind.Value.ToString().ToLowerInvariant() : "a tool")
                        + " of tier " + b.RequiredMiningTier + (best > 0 ? " (mine is tier " + best + ")" : " (I have none)");
                }
            }
            return null;
        }

        /// <summary>
        /// The cell a hit on p really takes a layer from: of a charcoal pile (BlockCharcoalPile.OnBlockBroken) the top of
        /// the column of charcoal p is in; any other block — p itself.
        /// </summary>
        BlockPos LayerTop(BlockPos p, Block b)
        {
            if (!(b is BlockCharcoalPile)) return p;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos top = p.Copy();
            for (int i = 0; i < 16; i++)
            {
                Block up = ba.GetBlock(top.UpCopy(), BlockLayersAccess.Solid);
                if (up == null || up.Code == null || up.FirstCodePart() != b.FirstCodePart()) break;
                top.Up();
            }
            return top;
        }

        /// <summary>
        /// The parts of a building that come down with it when it is taken apart: doors, beds, piles on the floor — and a fire
        /// pit not burning, kicked apart by hand as a player does (its grass and firewood drop; what lay in it too). 19.10
        /// 20:4x the player: «убери холодный костёр 504807 117 514911 из склада Бора» — «holds things or works». A lit one stays.
        /// </summary>
        static bool ClearablePlant(Block b)
        {
            string path = b.Code == null ? "" : b.Code.Path;
            return b.BlockMaterial == EnumBlockMaterial.Plant
                && (path.StartsWith("fruitingbush-") || path.StartsWith("berrybush-") || path.StartsWith("bigberrybush-") || path.StartsWith("sapling-"));
        }

        /// <summary>An empty container that is no store (a trough, a flower pot): broken and picked up as a thing.</summary>
        bool EmptyThing(BlockPos p)
        {
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(p);
            if (!(be is BlockEntityTrough || be is BlockEntityPlantContainer)) return false;
            var box = (BlockEntityContainer)be;
            if (box.Inventory == null) return false;
            foreach (ItemSlot slot in box.Inventory) if (!slot.Empty) return false;
            return true;
        }

        /// <summary>An empty store (a chest, a crate, a basket, a vessel): taken up only by store=true, the bot's own move.</summary>
        bool EmptyStore(BlockPos p)
        {
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(p);
            if (!(be is BlockEntityContainer box) || EmptyThing(p) || box.Inventory == null) return false;
            foreach (ItemSlot slot in box.Inventory) if (!slot.Empty) return false;
            return true;
        }

        static bool TakenDown(Block b)
        {
            string path = b.Code == null ? "" : b.Code.Path;
            return path.StartsWith("door-") || path.StartsWith("bed-") || path.StartsWith("groundstorage") || path.StartsWith("trapdoor-")
                || (path.StartsWith("firepit-") && path != "firepit-lit");
        }

        /// <summary>
        /// Digs out the blocks of a plan: cells=[[x,y,z],...] in the order given (stairs: each step top down), or
        /// box=[x1,y1,z1,x2,y2,z2] from the corner nearest the bot: up to 3 high a column at a time, top down
        /// (order=columns), deeper layer by layer from the top (order=layers). only=halite takes just those,
        /// keep=... never those. A block the bot cannot get at yet waits for a later pass; the answer lists what is left.
        /// takedown=true: a building taken apart to be built again — its doors, beds and piles come down too. whole=true:
        /// all or nothing — not begun if a block is too hard for the tools carried, failed if anything stays. store=true: an
        /// empty store (basket, chest, vessel) is taken up into the bag; one with anything in it is left. climb=true: a cell
        /// no place round it reaches is dug from the top of a pillar of the bag's blocks set by it, taken down after
        /// (ClimbToHit).
        /// </summary>
        IEnumerable<object> DigSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // dig plan=<name>: the cells of a plan in the bot's plans folder (claudebot/mine.py writes one), in its order.
            JArray stairSteps = null;
            if (o["plan"] != null && o["cells"] == null && o["box"] == null)
            {
                JObject saved = LoadPlan((string)o["plan"]);
                o = (JObject)o.DeepClone();
                o["cells"] = saved["dig"] ?? saved["cells"];
                if (o["cells"] == null) throw new TaskFail("plan " + (string)o["plan"] + " has nothing to dig");
                // A cellar's: the stair down to its door is its only way in and out (architect.py), checked (StairOut)
                if (saved["dig"] != null) stairSteps = saved["steps"] as JArray;
            }
            var plan = new List<BlockPos>();
            var cells = o["cells"] as JArray;
            // stands=[[x,y,z],...]: beside cells, the place each is hit from (a plan's, the vein's: veinplan.py).
            var stands = o["stands"] as JArray;
            Dictionary<long, BlockPos> standFor = null;
            if (cells != null)
            {
                for (int i = 0; i < cells.Count; i++)
                {
                    var c = cells[i] as JArray;
                    if (c == null || c.Count < 3) throw new TaskFail("cells=[[x,y,z],...]");
                    var cp = new BlockPos((int)c[0], (int)c[1], (int)c[2], 0);
                    plan.Add(cp);
                    var sp = stands != null && i < stands.Count ? stands[i] as JArray : null;
                    if (sp == null || sp.Count < 3) continue;
                    if (standFor == null) standFor = new Dictionary<long, BlockPos>();
                    standFor[Key(cp)] = new BlockPos((int)sp[0], (int)sp[1], (int)sp[2], 0);
                }
            }
            else
            {
                int[] b = BoxArg(o, "box");
                if (b == null) throw new TaskFail("what to dig? cells=[[x,y,z],...] in order, or box=[x1,y1,z1,x2,y2,z2]");
                long count = (long)(b[3] - b[0] + 1) * (b[4] - b[1] + 1) * (b[5] - b[2] + 1);
                if (count > 4096) throw new TaskFail("the box has " + count + " blocks, at most 4096");
                int rows = b[5] - b[2] + 1, width = b[3] - b[0] + 1, height = b[4] - b[1] + 1, line = 0;
                // From the corner nearest the bot, along the rows and back, as one walks.
                Vec3d me = bot.ServerPos.XYZ;
                bool flipX = Math.Abs(me.X - b[3] - 0.5) < Math.Abs(me.X - b[0] - 0.5);
                bool flipZ = Math.Abs(me.Z - b[5] - 0.5) < Math.Abs(me.Z - b[2] - 0.5);
                string order = (string)o["order"] ?? (height <= 3 ? "columns" : "layers");
                if (order == "columns")
                {
                    // A wall, a tunnel, a low room: a whole column top to bottom at a time, as a player digs a way in.
                    for (int zi = 0; zi < rows; zi++)
                    {
                        int z = flipZ ? b[5] - zi : b[2] + zi;
                        bool back = (zi % 2 == 1) != flipX;
                        for (int i = 0; i < width; i++)
                        {
                            int x = back ? b[3] - i : b[0] + i;
                            for (int y = b[4]; y >= b[1]; y--) plan.Add(new BlockPos(x, y, z, 0));
                        }
                    }
                }
                else
                {
                    // A pit or a deep room: layer by layer from the top, each layer from where the one above ended.
                    for (int y = b[4]; y >= b[1]; y--)
                    {
                        for (int zi = 0; zi < rows; zi++)
                        {
                            int z = ((b[4] - y) % 2 == 0) != flipZ ? b[2] + zi : b[5] - zi;
                            bool back = (line++ % 2 == 1) != flipX;
                            for (int i = 0; i < width; i++) plan.Add(new BlockPos(back ? b[3] - i : b[0] + i, y, z, 0));
                        }
                    }
                }
            }
            if (plan.Count > 4096) throw new TaskFail("the plan has " + plan.Count + " blocks, at most 4096");
            // The plan's land loaded first: a column not loaded reads as air, and every cell would pass for open already
            // (11.10 «dug 0 of 24; got nothing» for a copper vein 100 m from the bot — the ore was all there).
            if (plan.Count > 0)
            {
                int lx1 = int.MaxValue, lz1 = int.MaxValue, lx2 = int.MinValue, lz2 = int.MinValue;
                foreach (BlockPos p in plan)
                {
                    lx1 = Math.Min(lx1, p.X);
                    lz1 = Math.Min(lz1, p.Z);
                    lx2 = Math.Max(lx2, p.X);
                    lz2 = Math.Max(lz2, p.Z);
                }
                for (int i = 0; i < 40 && LoadArea(lx1, lz1, lx2, lz2) > 0; i++) yield return 0.25;
                if (LoadArea(lx1, lz1, lx2, lz2) > 0) throw new TaskFail("that place is not loaded yet: loading it now, dig again in a few seconds");
            }
            HashSet<long> stairCols = null;
            if (stairSteps != null && stairSteps.Count > 0)
            {
                string shut = StairOut(stairSteps, plan, out stairCols);
                if (shut != null) throw new TaskFail(shut, "blocked");
            }
            // whole=true: all or nothing (a building taken apart to be built again) — not begun when a block of it is too
            // hard for the tools the bot carries, and failed when anything stays, so nothing after it starts on a half.
            bool whole = (bool?)o["whole"] ?? false;
            if (whole)
            {
                string hard = TooHard(plan);
                if (hard != null) throw new TaskFail("not begun, nothing dug: " + hard);
            }
            System.Func<Block, bool> only = o["only"] == null ? null : BlockMatcher((string)o["only"]);
            System.Func<Block, bool> keep = o["keep"] == null ? null : BlockMatcher((string)o["keep"]);
            bool pickUp = (bool?)o["pickup"] ?? true;
            bool takedown = (bool?)o["takedown"] ?? false;
            bool garden = (bool?)o["garden"] ?? false;
            bool store = (bool?)o["store"] ?? false;
            bool climb = (bool?)o["climb"] ?? false;    // a cell nothing round it reaches: up a pillar of blocks (ClimbToHit)
            string forPlayer = ForPlayer(o);
            Dictionary<string, int> before = Carried();
            // Where the work is, to gather what falls there afterwards.
            double mx = 0, my = 0, mz = 0;
            foreach (BlockPos p in plan)
            {
                mx += p.X;
                my += p.Y;
                mz += p.Z;
            }
            int cnt = Math.Max(1, plan.Count), span = 4;
            var mid = new Vec3d(mx / cnt + 0.5, my / cnt + 0.5, mz / cnt + 0.5);
            foreach (BlockPos p in plan) span = Math.Max(span, (int)Math.Ceiling(Math.Sqrt(Sq(p.X + 0.5 - mid.X) + Sq(p.Y + 0.5 - mid.Y) + Sq(p.Z + 0.5 - mid.Z))) + 4);
            HashSet<long> lying = LyingAround(mid, span);
            var notes = new List<string>();
            int dug = 0, kept = 0;
            string stopped = null;
            var pending = plan;
            var outOfReach = new List<BlockPos>();
            for (int pass = 0; pass < 3 && pending.Count > 0 && stopped == null; pass++)
            {
                var later = new List<BlockPos>();
                int dugBefore = dug;
                foreach (BlockPos p in pending)
                {
                    if (stopped != null)
                    {
                        later.Add(p);
                        continue;
                    }
                    Block bl = ba.GetBlock(p, BlockLayersAccess.Solid);
                    if (bl == null || bl.Id == 0) continue;                      // open already
                    // (a cell with the plan's place to hit it from is tried from there: the plan was made again for it)
                    if (DigUnreachable(p) && !CanHit(p) && !(standFor != null && standFor.ContainsKey(Key(p))) && !climb)
                    {
                        outOfReach.Add(p);                                       // not got at a little ago: not walked at again
                        continue;
                    }
                    string why = DigRefusal(p, bl, only, keep, forPlayer, takedown, garden, store);
                    if (why != null)
                    {
                        if (why.Length > 0)
                        {
                            kept++;
                            if (notes.Count < 4 && !notes.Contains(why)) notes.Add(why);
                        }
                        continue;
                    }
                    // The plan's place to hit it from, walked to first when it is not within reach here — not the walk to the
                    // block itself, in the rock (23.10 e471: Клод's hematite a floor lower 4 m off, «no way there even with
                    // steps» half a minute a block, and on the live then a pillar up toward the sky).
                    BlockPos from;
                    if (standFor != null && standFor.TryGetValue(Key(p), out from) && !CanHit(p) && !InCell(bot.ServerPos.XYZ, from))
                    {
                        IEnumerator<object> go = WalkTo(Center(from), 0.5).GetEnumerator();
                        while (true)
                        {
                            try
                            {
                                if (!go.MoveNext()) break;
                            }
                            catch (TaskFail)
                            {
                                break;                                      // (the dig's own way to it, as before)
                            }
                            yield return go.Current;
                        }
                    }
                    // The bot itself on it (a cellar's lid it walked onto, 12.10 Добрыня: «dug nothing» four times): a step aside
                    // first, as a player steps off the block he is to dig.
                    if (!garden && InCell(bot.ServerPos.XYZ, p.UpCopy()))
                    {
                        foreach (object s in MoveOutOf(p.UpCopy(), null)) yield return s;
                    }
                    if (Occupied(p.UpCopy()) && !(garden && InCell(bot.ServerPos.XYZ, p.UpCopy()))) // garden worker steps off below
                    {
                        later.Add(p);
                        continue;
                    }
                    var outcome = new string[2];
                    System.Func<string> guard = null;
                    if (garden) guard = () =>
                    {
                        Block current = ba.GetBlock(p, BlockLayersAccess.Solid);
                        if (current.Id != bl.Id) return "garden soil changed before digging at " + P(p);
                        if (Occupied(p.UpCopy())) return "someone stands on the garden soil at " + P(p);
                        return DigRefusal(p, current, only, keep, forPlayer, takedown, true);
                    };
                    // A pile of layers (charcoal out of a pit, BlockLayeredSlowDig) loses one layer a hit, and of a charcoal
                    // column the game takes the top layer whatever cell is hit: hit again, from the column's top, till the
                    // cell is open, as a player digs a pile down (18.10 Клод at the cellar pit: charcoalpile-2 → -1 read as
                    // «dug nothing; 1 not dug yet», and 108 under a pile at 109 never changed).
                    BlockPos at = LayerTop(p, bl);
                    for (int layer = 0; layer < 64; layer++)
                    {
                        Block was = ba.GetBlock(at, BlockLayersAccess.Solid);
                        // The tool of a tier that takes it into the hand (Minestair.cs EquipFor): quartz and coal in shale
                        // need an iron pickaxe, the first one in the bag may be copper (22.10, the vein's plan digs by `dig`).
                        if (!garden) EquipFor(was);
                        foreach (object s in DigBlock(at, outcome, guard, false, StoreTakenUp(at, store))) yield return s;
                        if (outcome[1] != null || !(bl is BlockLayeredSlowDig)) break;
                        Block now = ba.GetBlock(p, BlockLayersAccess.Solid);
                        if (now.Id == 0 || ba.GetBlock(at, BlockLayersAccess.Solid).Id == was.Id || !(now is BlockLayeredSlowDig)) break;
                        at = LayerTop(p, now);
                    }
                    if (outcome[1] != null) stopped = outcome[1];
                    if (ba.GetBlock(p, BlockLayersAccess.Solid).Id == 0)
                    {
                        dug++;
                        if (dug % 5 == 0) Progress("dug " + dug + " of " + plan.Count);
                        continue;
                    }
                    if (climb && outcome[0] != null && outcome[1] == null && !CanHit(p))
                    {
                        // No place round it reaches it: up a pillar of the bag's blocks by it, as a player (ClimbToHit)
                        var up = new string[2];
                        foreach (object s in ClimbToHit(p, up)) yield return s;
                        if (ba.GetBlock(p, BlockLayersAccess.Solid).Id == 0)
                        {
                            dug++;
                            continue;
                        }
                        if (up[0] != null) outcome[0] = up[0];
                        if (up[1] != null) stopped = up[1];
                    }
                    if (outcome[0] != null && notes.Count < 4 && !notes.Contains(outcome[0])) notes.Add(outcome[0]);
                    if (outcome[0] != null && outcome[1] == null && !CanHit(p))
                    {
                        // Not to be got at (no way there even with steps, out of reach, out of sight): not walked at again
                        // in the next passes, and named apart for the one who sent it (18.10 e255 Клод: clay at the bottom
                        // of his pit, 12 cells, each tried again and again — «caught on the way», «no way there», 2 minutes
                        // a seq, and the next seq sent the same cells).
                        outOfReach.Add(p);
                        digUnreach[Key(p)] = Seconds + DigUnreachSec;
                        digUnreachAt[Key(p)] = p.Copy();
                        continue;
                    }
                    later.Add(p);
                }
                pending = later;
                if (dug == dugBefore) break;                    // a whole pass without progress: the rest is out of reach
            }
            pending = new List<BlockPos>(pending);
            pending.AddRange(outOfReach);
            if (pickUp && dug > 0 && stopped != "my bag is full")
            {
                var swept = new string[2];
                // what the dig was for is kept, however full the bag (only= names it; want=true: whatever it dug — №81)
                System.Func<ItemStack, bool> wanted = ((bool?)o["want"] ?? false) ? (System.Func<ItemStack, bool>)(st => st != null)
                    : o["only"] != null ? Matcher((string)o["only"]) : null;
                foreach (object s in SweepUp(lying, mid, span, swept, wanted)) yield return s;
                if (swept[1] != null && stopped == null) stopped = swept[1];
            }
            var left = new StringBuilder();
            for (int i = 0; i < pending.Count && i < 12; i++) left.Append(i == 0 ? "" : "; ").Append(P(pending[i]));
            if (pending.Count > 12) left.Append("; ...");
            var far = new StringBuilder();
            for (int i = 0; i < outOfReach.Count && i < 16; i++) far.Append(i == 0 ? "" : "; ").Append(P(outOfReach[i]));
            // Left under the feet: not a pit dug straight down (19.10 e373: Клод's shut him in, and the walk out filled it).
            BlockPos deep = null;
            foreach (BlockPos p in pending) if (p.Y < bot.ServerPos.Y - 1.5 && (deep == null || p.Y < deep.Y)) deep = p;
            string tail = (pending.Count > 0 ? "; " + pending.Count + " not dug yet: " + left : "")
                + (outOfReach.Count > 0 ? "; out of reach " + outOfReach.Count + ": " + far : "")
                + (kept > 0 ? "; " + kept + " left on purpose" : "")
                + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : "")
                + (deep != null ? " (to get down to what lies under me: " + DescendOrder(new Vec3d(deep.X, deep.Y, deep.Z)) + " digs a staircase; a hole straight down shuts me in)" : "");
            // A cellar's stair left shut: failed, so the build after it does not wall the digger in (StairOut, e150).
            if (stairCols != null)
            {
                var shutLeft = new List<string>();
                foreach (BlockPos p in pending)
                    if (stairCols.Contains(Key(p)) && !Free(p) && shutLeft.Count < 6) shutLeft.Add(P(p));
                if (shutLeft.Count > 0)
                    throw new TaskFail("dug " + dug + " of " + plan.Count + ", but the cellar's stair out is not open yet (" + string.Join("; ", shutLeft.ToArray())
                        + "): the room is not to be built before its way out is dug" + tail, "blocked");
            }
            if (dug == 0 && (stopped != null || pending.Count > 0)) throw new TaskFail("dug nothing" + (stopped != null ? ": " + stopped : "") + tail);
            // Every block there was to dig refused (a chest, a door, someone's building): not «ok» with nothing done — the
            // agent read «ok» and said «вынул» while the trough stood (23.11 «Проба» e272/e269).
            if (dug == 0 && kept > 0) throw new TaskFail("dug none of " + plan.Count + ": " + kept + " refused" + tail, "blocked");
            if (whole && pending.Count > 0) throw new TaskFail("dug " + dug + " of " + plan.Count + ", not all" + (stopped != null ? " (stopped: " + stopped + ")" : "") + tail);
            job.Status = "dug " + dug + " of " + plan.Count + " planned blocks" + (stopped != null ? " (stopped: " + stopped + ")" : "") + tail
                + "; got " + Gained(before) + "; " + CarriedText();
        }

        /// <summary>
        /// A cellar's stair out (its plan's steps, the door's foot first, architect.py), looked at before its pit is dug: every
        /// step and the room over it open once the plan is dug, the head room over the top step and the land one step on.
        /// Land rising over it (soil, gravel, rock the tools carried take) is put at the front of the plan, top down; what is
        /// built or set there (a log stack, a store, a wall) is words: the way out would stay shut, and the room built from
        /// inside after the dig would shut the digger in. 16.11 «Проба» e150: Ярополк's cellar-80450, its stair up east
        /// under the village's pine log stack at 48746..48749 112–113 — three cells of the stair «out of reach», the room
        /// walled and its door hung round him, and no way up from its doorstep. must: the cells of the stair the dig must
        /// leave open (DigSkill fails if one stays, so the build after it does not start).
        /// </summary>
        string StairOut(JArray steps, List<BlockPos> plan, out HashSet<long> must)
        {
            must = null;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var st = new List<BlockPos>();
            foreach (JToken t in steps)
            {
                var a = t as JArray;
                if (a != null && a.Count >= 3) st.Add(new BlockPos((int)a[0], (int)a[1], (int)a[2], 0));
            }
            if (st.Count == 0) return null;
            var cols = new HashSet<long>();
            foreach (BlockPos s in st) cols.Add(((long)s.X << 32) ^ (uint)s.Z);
            var inPlan = new HashSet<long>();
            must = new HashSet<long>();
            foreach (BlockPos p in plan)
            {
                inPlan.Add(Key(p));
                if (cols.Contains(((long)p.X << 32) ^ (uint)p.Z)) must.Add(Key(p));
            }
            var check = new List<BlockPos>();
            foreach (BlockPos s in st)
            {
                check.Add(s);
                check.Add(s.UpCopy());
            }
            BlockPos top = st[st.Count - 1];
            check.Add(top.UpCopy(2));
            if (st.Count >= 2)
            {
                BlockPos before = st[st.Count - 2];
                var exit = new BlockPos(top.X + Math.Sign(top.X - before.X), top.Y + 1, top.Z + Math.Sign(top.Z - before.Z), 0);
                check.Add(exit);
                check.Add(exit.UpCopy());
            }
            var extra = new List<BlockPos>();
            foreach (BlockPos q in check)
            {
                if (inPlan.Contains(Key(q)) || Free(q)) continue;
                Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                if (b == null || b.Id == 0 || b.Replaceable >= 6000) continue;          // grass, a layer of snow
                if (HoleWall(b) && ba.GetBlockEntity(q) == null && b.RequiredMiningTier <= CarriedTier(ToolFor(b)))
                {
                    extra.Add(q);
                    continue;
                }
                return "not begun, nothing dug: the cellar's stair out comes up at " + P(q) + " into " + b.Code.Path
                    + (HoleWall(b) ? " (too hard for the tools I carry)" : " (built or set there, not mine to dig away)")
                    + ": its way out would stay shut, and the room built from inside would shut me in — clear it, or draw the cellar where its stair comes up into the open";
            }
            if (extra.Count > 0)
            {
                extra.Sort((e1, e2) => e2.Y.CompareTo(e1.Y));
                plan.InsertRange(0, extra);
                foreach (BlockPos q in extra) must.Add(Key(q));
                Progress("the land over the cellar's stair dug too: " + extra.Count + " block(s) from " + P(extra[0]));
            }
            return null;
        }

        // ---- cells a dig could not get at lately (e255): the next dig does not walk at them again, the routine and the
        // agent see them in state.json (bot.digUnreach) and send others ----
        const double DigUnreachSec = 1800;
        readonly Dictionary<long, double> digUnreach = new Dictionary<long, double>();
        readonly Dictionary<long, BlockPos> digUnreachAt = new Dictionary<long, BlockPos>();

        bool DigUnreachable(BlockPos p)
        {
            double until;
            return digUnreach.TryGetValue(Key(p), out until) && until > Seconds;
        }

        JArray DigUnreachJson()
        {
            if (digUnreach.Count == 0) return null;
            var a = new JArray();
            foreach (long k in new List<long>(digUnreach.Keys))
            {
                if (digUnreach[k] <= Seconds)
                {
                    digUnreach.Remove(k);
                    digUnreachAt.Remove(k);
                    continue;
                }
                BlockPos p = digUnreachAt[k];
                if (a.Count < 64) a.Add(new JArray(p.X, p.Y, p.Z));
            }
            return a.Count > 0 ? a : null;
        }

        const int ClimbMax = 6;             // blocks a pillar to hit a high cell may take (a wall of a hut and its eaves)

        /// <summary>
        /// A cell nothing round it reaches — a roof's ridge end with a tree's leaves in it, 5 over the ground («Брод» №27,
        /// 01.11: Будимир's «out of reach … no path to 512096.5 121 513813.5»): a spot by it (two blocks round, the ground
        /// up to 6 under it) whose column is open, a pillar of the bag's blocks there as a player pillars up (Pits.cs
        /// PillarUp), the cell hit from its top, the pillar dug away again from the top and its blocks picked up.
        /// outcome[0]: why not, when it stays; outcome[1]: what stops the whole dig (the bag full).
        /// </summary>
        IEnumerable<object> ClimbToHit(BlockPos target, string[] outcome)
        {
            Vec3d centre = MidOf(target);
            Vec3d me = bot.ServerPos.XYZ;
            var feet = new List<BlockPos>();
            var ups = new List<int>();
            var onto = new List<BlockPos>();        // the ledge stepped onto from the pillar's top, or null: hit from the top
            var scores = new List<double>();
            for (int dx = -2; dx <= 2; dx++)
            {
                for (int dz = -2; dz <= 2; dz++)
                {
                    if (dx == 0 && dz == 0) continue;
                    for (int dy = -8; dy <= 0; dy++)
                    {
                        var f = new BlockPos(target.X + dx, target.Y + dy, target.Z + dz, 0);
                        // (a spot over the body's feet is a roof's or a wall's top no walk gets up to: the ledge way below)
                        if (f.Y > me.Y + 1.2 || !Standable(f)) continue;
                        for (int h = 1; h <= ClimbMax; h++)
                        {
                            bool open = true;
                            for (int k = 0; k < h + 2 && open; k++) open = Free(f.UpCopy(k));
                            if (!open) break;
                            Vec3d eye = EyeAt(new Vec3d(f.X + 0.5, f.Y + h, f.Z + 0.5));
                            if (eye.DistanceTo(centre) > Reach - 0.2 || !InSightFrom(eye, target)) continue;
                            // the fewest blocks, the nearest, and down where the body walks (a spot on a roof's top is
                            // «standable» and no way up to it — the stand's hut, 01.11)
                            double score = h * 16 + Sq(f.X + 0.5 - me.X) + Sq(f.Z + 0.5 - me.Z) + Sq(Math.Max(0, f.Y - me.Y)) * 24;
                            int i = 0;
                            while (i < scores.Count && scores[i] <= score) i++;
                            feet.Insert(i, f);
                            ups.Insert(i, h);
                            onto.Insert(i, null);
                            scores.Insert(i, score);
                            break;
                        }
                    }
                }
            }
            // A ledge by it the target is hit from (a roof's top, a wall's), which no walk gets up to: a pillar by the
            // ledge and a step over onto it, as a player climbs onto a roof (the stand's hut, 01.11: the leaf in sight only
            // from the roof by it, the wall and the oak's crown between it and any pillar on the ground)
            int[][] sides = { new[] { 1, 0 }, new[] { -1, 0 }, new[] { 0, 1 }, new[] { 0, -1 } };
            int ledgesSeen = 0;
            for (int dx = -3; dx <= 3; dx++)
            {
                for (int dz = -3; dz <= 3; dz++)
                {
                    for (int dy = -4; dy <= 1; dy++)
                    {
                        var r = new BlockPos(target.X + dx, target.Y + dy, target.Z + dz, 0);
                        if (!Standable(r)) continue;
                        Vec3d eye = EyeAt(new Vec3d(r.X + 0.5, r.Y, r.Z + 0.5));
                        if (eye.DistanceTo(centre) > Reach - 0.2 || !InSightFrom(eye, target)) continue;
                        ledgesSeen++;
                        foreach (int[] sd in sides)
                        {
                            for (int h = 1; h <= ClimbMax; h++)
                            {
                                var f = new BlockPos(r.X + sd[0], r.Y - h, r.Z + sd[1], 0);
                                if (f.Y > me.Y + 1.2 || !Standable(f)) continue;
                                bool open = true;
                                for (int k = 0; k < h + 2 && open; k++) open = Free(f.UpCopy(k));
                                if (!open) continue;
                                double score = h * 16 + 8 + Sq(f.X + 0.5 - me.X) + Sq(f.Z + 0.5 - me.Z) + Sq(Math.Max(0, f.Y - me.Y)) * 24;
                                int i = 0;
                                while (i < scores.Count && scores[i] <= score) i++;
                                feet.Insert(i, f);
                                ups.Insert(i, h);
                                onto.Insert(i, r);
                                scores.Insert(i, score);
                                break;
                            }
                        }
                    }
                }
            }
            if (feet.Count == 0)
            {
                outcome[0] = "out of reach from anywhere round it, a pillar of up to " + ClimbMax + " blocks too ("
                    + (ledgesSeen > 0 ? ledgesSeen + " places it is hit from, none with open ground by them to pillar up from"
                                      : "no place round it it is hit from") + ")";
                yield break;
            }
            int carried = StepBlocksCarried(false);
            BlockPos foot = null, ledge = null;
            int up = 0;
            string why = null;
            for (int k = 0; k < feet.Count && k < 4; k++)
            {
                if (carried < ups[k])
                {
                    why = why ?? "to reach " + P(target) + " I would pillar up " + ups[k] + " at " + P(feet[k]) + ", but I carry "
                        + carried + " blocks to stand on (soil, stone, cobble)";
                    continue;
                }
                if (!SameCell(BodyFeet(), feet[k]))
                {
                    IEnumerator<object> go = WalkTo(Center(feet[k]), 0.3).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!go.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            why = "no way to the foot of a pillar at " + P(feet[k]) + ": " + f.Message;
                            break;
                        }
                        yield return go.Current;
                    }
                }
                if (SameCell(BodyFeet(), feet[k]))
                {
                    foot = feet[k];
                    up = ups[k];
                    ledge = onto[k];
                    break;
                }
                why = why ?? "could not get to the foot of a pillar at " + P(feet[k]) + " (at " + P(bot.ServerPos.XYZ) + ")";
            }
            if (foot == null)
            {
                outcome[0] = why;
                yield break;
            }
            int put = 0;
            for (int i = 0; i < up; i++)
            {
                ItemSlot slot = StepSlot(false);
                if (slot == null) break;
                var ok = new bool[1];
                foreach (object s in PillarUp(FeetCell(bot.ServerPos.XYZ), slot, ok)) yield return s;
                if (!ok[0]) break;
                put++;
            }
            BlockPos top = foot.UpCopy(put);
            if (put == up && ledge != null)
            {
                foreach (object s in StepOver(ledge)) yield return s;
            }
            if (put == up && CanHit(target))
            {
                foreach (object s in DigBlock(target, outcome)) yield return s;
            }
            else
            {
                outcome[0] = "up " + put + " of " + up + " on a pillar at " + P(foot) + (ledge != null ? " by " + P(ledge) : "")
                    + " and still out of reach";
            }
            if (ledge != null && !SameCell(BodyFeet(), top))
            {
                foreach (object s in StepOver(top)) yield return s;
                if (!SameCell(BodyFeet(), top))
                {
                    // Not back on its top: the pillar stays, the way down (a player hopping off a roof the same)
                    Progress("the pillar at " + P(foot) + " stays: not back onto it from " + P(bot.ServerPos.XYZ));
                    yield break;
                }
            }
            // Down again: the pillar from its top, each block under the feet, as a player digs his way down
            for (int i = put - 1; i >= 0; i--)
            {
                BlockPos c = foot.UpCopy(i);
                if (Free(c)) continue;
                var dug = new string[2];
                foreach (object s in DigBlock(c, dug, null, true, BreakWhy.Way)) yield return s;
                if (!Free(c)) break;
                yield return 0.4;                                        // (the fall onto the next one)
            }
            foreach (object s in PickUpStepBlocks(Center(foot), 3)) yield return s;
        }

        /// <summary>A step over to the next cell at the same height (from a pillar's top onto a ledge and back).</summary>
        IEnumerable<object> StepOver(BlockPos cell)
        {
            IEnumerator<object> go = WalkPlain(Center(cell), 0.25, 8).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!go.MoveNext()) break;
                }
                catch (TaskFail)
                {
                    break;
                }
                yield return go.Current;
            }
        }
    }
}
