using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Breaking blocks like a player: only blocks the bot can see and reach, with the tool a player takes for them
    /// (pickaxe for stone and ore, shovel for soil, gravel and sand, axe for wood) if its tier allows, for the time
    /// the game gives (resistance / mining speed) with the crack growing; then the block breaks as the game breaks
    /// it (its drops, cave-ins) and the tool wears. mine looks for a kind of block (halite in a wall); dig
    /// (Digging.cs) follows a plan of blocks Claude made.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation PickHitSound = new AssetLocation("game:sounds/block/rock-hit-pickaxe");

        static bool FullCube(Block b)
        {
            if (b == null || b.Id == 0 || b.CollisionBoxes == null || b.CollisionBoxes.Length != 1) return false;
            Cuboidf c = b.CollisionBoxes[0];
            return c.X1 <= 0 && c.Y1 <= 0 && c.Z1 <= 0 && c.X2 >= 1 && c.Y2 >= 1 && c.Z2 >= 1;
        }

        /// <summary>
        /// FullCube of the block at p, a multiblock's part taken as its main block: the upper half of a door (a multiblock
        /// part, a full box of its own) is no wall to the eye (17.11 sandbox e152: the ground in a doorstep was «can't see it
        /// from where I stand» from the doorway, the door's upper half taken for a block).
        /// </summary>
        static bool FullCubeAt(IBlockAccessor ba, BlockPos p)
        {
            Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
            if (b is BlockMultiblock mb && mb.OffsetInv != null) b = ba.GetBlock(p.AddCopy(mb.OffsetInv), BlockLayersAccess.Solid);
            return FullCube(b);
        }

        /// <summary>A side of the block open to the air: a player can only hit blocks they can see.</summary>
        bool Exposed(BlockPos pos)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockFacing f in BlockFacing.ALLFACES)
            {
                if (!FullCubeAt(ba, pos.AddCopy(f))) return true;
            }
            return false;
        }

        /// <summary>One of the block's open sides can be seen from the bot's eyes, no full block in between.</summary>
        bool InSight(BlockPos pos)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d eye = EyeAt(bot.ServerPos.XYZ);
            foreach (BlockFacing f in BlockFacing.ALLFACES)
            {
                if (FullCubeAt(ba, pos.AddCopy(f))) continue;     // that side is covered
                var c = new Vec3d(pos.X + 0.5 + f.Normalf.X * 0.51, pos.Y + 0.5 + f.Normalf.Y * 0.51, pos.Z + 0.5 + f.Normalf.Z * 0.51);
                if (ClearLine(eye, c, pos)) return true;
            }
            return false;
        }

        /// <summary>One of the block's open sides seen from an eye at some other place (where the bot might stand).</summary>
        bool InSightFrom(Vec3d eye, BlockPos pos)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockFacing f in BlockFacing.ALLFACES)
            {
                if (FullCubeAt(ba, pos.AddCopy(f))) continue;
                var c = new Vec3d(pos.X + 0.5 + f.Normalf.X * 0.51, pos.Y + 0.5 + f.Normalf.Y * 0.51, pos.Z + 0.5 + f.Normalf.Z * 0.51);
                if (ClearLine(eye, c, pos)) return true;
            }
            return false;
        }

        /// <summary>
        /// Walks to the nearest spot to stand on round a block (4 blocks each way, from 4 under it to 1 over) from which
        /// it is within reach and one of its open sides is in sight; nothing when there is none or no way there.
        /// </summary>
        IEnumerable<object> StandToHit(BlockPos target, bool avoidTargetColumn = false)
        {
            Vec3d centre = MidOf(target);
            System.Func<Vec3d, bool> fromEye = eye => eye.DistanceTo(centre) <= Reach - 0.2 && InSightFrom(eye, target);
            foreach (object s in StandWhere(target, fromEye, avoidTargetColumn)) yield return s;
        }

        /// <summary>
        /// Walks to a spot round a place (4 blocks each way, from 4 under it to 1 over) from whose eye fromEye holds, the
        /// nearest first; when the way to it fails (a step up under a low ceiling, a pocket the body does not fit), the next
        /// one, up to four, as a player tries another side. 18.10 e289 Клод in a coal seam: one spot only, a step up from the
        /// tunnel he could not take, and the block was left «can't see it from where I stand».
        /// </summary>
        IEnumerable<object> StandWhere(BlockPos target, System.Func<Vec3d, bool> fromEye, bool avoidTargetColumn = false)
        {
            Vec3d me = bot.ServerPos.XYZ;
            var spots = new List<BlockPos>();
            var dist = new List<double>();
            for (int dx = -4; dx <= 4; dx++)
            {
                for (int dz = -4; dz <= 4; dz++)
                {
                    if (avoidTargetColumn && dx == 0 && dz == 0) continue;
                    for (int dy = -4; dy <= 1; dy++)
                    {
                        var f = new BlockPos(target.X + dx, target.Y + dy, target.Z + dz, 0);
                        if (!Standable(f)) continue;
                        if (!fromEye(EyeAt(new Vec3d(f.X + 0.5, f.Y, f.Z + 0.5)))) continue;
                        double d = Sq(f.X + 0.5 - me.X) + Sq(f.Y - me.Y) * 2 + Sq(f.Z + 0.5 - me.Z);
                        int i = 0;
                        while (i < dist.Count && dist[i] <= d) i++;
                        spots.Insert(i, f);
                        dist.Insert(i, d);
                    }
                }
            }
            for (int k = 0; k < spots.Count && k < 4; k++)
            {
                BlockPos best = spots[k];
                IEnumerator<object> walk = WalkTo(new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5), avoidTargetColumn ? 0.1 : 0.4, 8).GetEnumerator();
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
                if (fromEye(EyeAt(bot.ServerPos.XYZ)) && !(avoidTargetColumn && FeetOnBlock(target, bot.ServerPos.XYZ))) yield break;
            }
        }

        /// <summary>The line reaches the target block (or its end) without passing through a full block.</summary>
        bool ClearLine(Vec3d from, Vec3d to, BlockPos target)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            double len = from.DistanceTo(to);
            var q = new BlockPos(0, 0, 0, 0);
            for (double t = 0.2; t < len; t += 0.1)
            {
                double k = t / len;
                q.Set((int)Math.Floor(from.X + (to.X - from.X) * k), (int)Math.Floor(from.Y + (to.Y - from.Y) * k), (int)Math.Floor(from.Z + (to.Z - from.Z) * k));
                if (q.X == target.X && q.Y == target.Y && q.Z == target.Z) return true;
                if (FullCubeAt(ba, q)) return false;
            }
            return true;
        }

        /// <summary>
        /// The game's mining speed of what is in hand on a block. For stone and ore the game multiplies by the
        /// player's miningSpeedMul stat and needs a player for it; the bot's own entity has the same stat.
        /// </summary>
        float MiningSpeedOf(ItemSlot slot, BlockSelection sel, Block block)
        {
            CollectibleObject tool = slot.Itemstack.Collectible;
            EnumBlockMaterial mat = block.GetBlockMaterial(sapi.World.BlockAccessor, sel.Position);
            if (mat != EnumBlockMaterial.Ore && mat != EnumBlockMaterial.Stone) return tool.GetMiningSpeed(slot.Itemstack, sel, block, null);
            float trait = bot.Stats.GetBlended("miningSpeedMul");
            // GetMiningSpeeds returns a Dictionary, which the mod compiler cannot take from the API: through reflection.
            var table = typeof(CollectibleObject).GetMethod("GetMiningSpeeds").Invoke(tool, new object[] { slot }) as System.Collections.IDictionary;
            if (table == null || !table.Contains(mat)) return trait;
            return (float)table[mat] * trait * GlobalConstants.ToolMiningSpeedModifier;
        }

        /// <summary>The kind of tool a player takes for a block, or null when hands will do.</summary>
        static EnumTool? ToolFor(Block b)
        {
            switch (b.BlockMaterial)
            {
                case EnumBlockMaterial.Stone:
                case EnumBlockMaterial.Ore:
                case EnumBlockMaterial.Brick:
                case EnumBlockMaterial.Ceramic:
                case EnumBlockMaterial.Metal:
                case EnumBlockMaterial.Ice:
                    return EnumTool.Pickaxe;
                case EnumBlockMaterial.Soil:
                case EnumBlockMaterial.Gravel:
                case EnumBlockMaterial.Sand:
                case EnumBlockMaterial.Snow:
                    return EnumTool.Shovel;
                case EnumBlockMaterial.Wood:
                    return EnumTool.Axe;
            }
            return null;
        }

        const int KeepTier = 3;     // bronze and up: a tool too dear for what a weaker one (or the hands) takes

        /// <summary>
        /// The weakest tool of the kind that takes the block (tier ≥ need) into the hand — of equal tiers the most worn one
        /// that still has 2 uses or more; a dearer one only when nothing weaker will do. No such tool and the block
        /// takes bare hands (soil, sand, gravel: tier 0): a bronze-or-better tool of another kind is put away, not worn on
        /// it. 07.11 «Железный Брод» №45: Тихомир's only bronze pickaxe, kept in the hand from the mine, wore out on
        /// common rock and soil with a flint shovel and a copper pickaxe in the bag — and tin for one cast more only.
        /// </summary>
        bool EquipLeast(EnumTool kind, int need)
        {
            ItemSlot hand = bot.RightHandItemSlot;
            ItemStack best = null;
            int bestTier = int.MaxValue, bestLeft = int.MaxValue;
            System.Action<ItemStack> look = st =>
            {
                if (st == null || !IsToolOf(st, kind) || PlayerOnlyInHand(st)) return;
                int tier = st.Collectible.ToolTier, left = st.Collectible.GetRemainingDurability(st);
                if (tier < need || left <= 1) return;
                if (tier < bestTier || (tier == bestTier && left < bestLeft))
                {
                    best = st;
                    bestTier = tier;
                    bestLeft = left;
                }
            };
            look(hand.Empty ? null : hand.Itemstack);
            for (int i = 0; i < bag.Count; i++) look(bag[i].Empty ? null : bag[i].Itemstack);
            if (best != null)
            {
                if (!hand.Empty && ReferenceEquals(hand.Itemstack, best)) return true;
                ItemStack chosen = best;
                return Equip(st => ReferenceEquals(st, chosen));
            }
            if (need <= 0 && !hand.Empty && hand.Itemstack.Collectible.Tool != null && hand.Itemstack.Collectible.ToolTier >= KeepTier)
                Unequip();
            return false;
        }

        static bool IsToolOf(ItemStack st, EnumTool kind) =>
            st != null && st.Collectible.Tool == kind && !st.Collectible.Code.Path.StartsWith("prospectingpick");

        /// <summary>Blocks whose code has any of the parts: "halite", "rock|ore".</summary>
        static System.Func<Block, bool> BlockMatcher(string what)
        {
            string[] parts = what.ToLowerInvariant().Split('|');
            return b =>
            {
                if (b == null || b.Id == 0 || b.Code == null) return false;
                string c = b.Code.ToShortString().ToLowerInvariant();
                foreach (string part in parts)
                {
                    if (part.Trim().Length > 0 && c.Contains(part.Trim())) return true;
                }
                return false;
            };
        }

        /// <summary>
        /// Mines blocks whose code has what (halite, rock-granite, ore-...) around a point or the bot, nearest first,
        /// up to n. Only on the levels of a wall (ymin..ymax, by default where the bot's body is: the floor stays), and
        /// with through=rock (or shale|granite...) it breaks other blocks in the way to get at hidden ones.
        /// </summary>
        IEnumerable<object> MineSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string what = What(o, null);
            System.Func<Block, bool> wanted = BlockMatcher(what);
            string through = (string)o["through"];
            System.Func<Block, bool> breakable = through == null ? null : BlockMatcher(through);
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            if (o["x"] != null && o["y"] == null) center.Y = bot.ServerPos.Y;     // under ground the surface is no guide
            int y0 = (int)Math.Floor(center.Y);
            int ymin = (int?)o["ymin"] ?? y0, ymax = (int?)o["ymax"] ?? y0 + 1;
            int r = Math.Min(12, (int?)o["r"] ?? 6);
            int n = Math.Max(1, (int?)o["n"] ?? 8);
            bool pickUp = (bool?)o["pickup"] ?? true;
            string forPlayer = ForPlayer(o);
            foreach (object s in Fetch("pickaxe")) yield return s;
            var skip = new HashSet<long>();
            var column = new List<BlockPos>();      // the rest of a column just opened: a way in must be tall enough to walk
            Dictionary<string, int> before = Carried();
            HashSet<long> lying = LyingAround(center, r + 4);
            int mined = 0, broke = 0;
            string lastWhy = null, stopped = null;
            for (int guard = 0; guard < n * 8 + 20 && mined < n && stopped == null; guard++)
            {
                Vec3d me = bot.ServerPos.XYZ;
                BlockPos target = null;
                while (column.Count > 0 && target == null)
                {
                    BlockPos c = column[0];
                    column.RemoveAt(0);
                    Block cb = ba.GetBlock(c, BlockLayersAccess.Solid);
                    if (FullCube(cb) && (wanted(cb) || (breakable != null && breakable(cb))) && !skip.Contains(Key(c))
                        && !Occupied(c.UpCopy()) && WorkBlocked(c, forPlayer) == null) target = c;
                }
                List<BlockPos> found = target != null ? new List<BlockPos>() : FindBlocks(center, r, 6, wanted, 256);
                found.Sort((a, b) => (Sq(a.X + 0.5 - me.X) + Sq(a.Y + 0.5 - me.Y) + Sq(a.Z + 0.5 - me.Z))
                    .CompareTo(Sq(b.X + 0.5 - me.X) + Sq(b.Y + 0.5 - me.Y) + Sq(b.Z + 0.5 - me.Z)));
                int hiddenTried = 0;
                foreach (BlockPos p in found)
                {
                    if (p.Y < ymin || p.Y > ymax || skip.Contains(Key(p)) || Occupied(p.UpCopy())) continue;
                    string blocked = WorkBlocked(p, forPlayer);
                    if (blocked != null) { lastWhy = blocked; skip.Add(Key(p)); continue; }
                    if (Exposed(p)) { target = p; break; }
                    if (breakable == null || hiddenTried++ >= 6) continue;
                    target = WayTo(p, ymin, ymax, b => wanted(b) || breakable(b), skip, forPlayer);
                    if (target != null) break;
                }
                if (target == null) break;
                bool isWanted = wanted(ba.GetBlock(target));
                var outcome = new string[2];
                foreach (object s in DigBlock(target, outcome)) yield return s;
                skip.Add(Key(target));
                if (outcome[1] != null) { stopped = outcome[1]; break; }
                if (outcome[0] != null)
                {
                    lastWhy = outcome[0];
                    Progress("not at " + P(target) + ": " + outcome[0]);
                    continue;
                }
                if (ba.GetBlock(target).Id != 0) continue;
                if (isWanted) mined++;
                else broke++;
                for (int y = ymin; y <= ymax; y++)
                {
                    if (y != target.Y) column.Add(new BlockPos(target.X, y, target.Z, 0));
                }
                Progress("mined " + mined + " " + what + (broke > 0 ? ", broke " + broke + " in the way" : "") + " so far");
            }
            if (pickUp && mined + broke > 0 && stopped != "my bag is full")
            {
                var swept = new string[2];
                foreach (object s in SweepUp(lying, center, r + 4, swept)) yield return s;
                if (swept[1] != null && stopped == null) stopped = swept[1];
            }
            if (mined == 0) throw new TaskFail(stopped ?? ("nothing mined: " + (lastWhy ?? "no " + what + " I can get at within " + r + " m of "
                + P(center) + " on levels " + ymin + ".." + ymax + (breakable == null ? " (through=rock lets me break other rock in the way)" : ""))));
            job.Status = "mined " + mined + " " + what + (broke > 0 ? " (broke " + broke + " other blocks in the way)" : "")
                + (stopped != null ? " (" + stopped + ")" : "") + "; got " + Gained(before) + "; " + CarriedText();
        }

        /// <summary>
        /// The block to break first to get at a hidden one, through blocks the bot may break on the levels it may
        /// dig: of the open ones, the one with the shortest way in from where the bot stands (blocks to the hidden
        /// one plus the distance to the bot), so it digs straight in from its own side. Null if there is no way.
        /// </summary>
        BlockPos WayTo(BlockPos hidden, int ymin, int ymax, System.Func<Block, bool> passable, HashSet<long> skip, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d me = bot.ServerPos.XYZ;
            var seen = new HashSet<long>();
            seen.Add(Key(hidden));
            var queue = new List<BlockPos>();
            var depth = new List<int>();
            queue.Add(hidden);
            depth.Add(0);
            BlockPos best = null;
            double bestCost = double.MaxValue;
            for (int i = 0; i < queue.Count && i < 400; i++)
            {
                foreach (BlockFacing f in BlockFacing.ALLFACES)
                {
                    BlockPos nb = queue[i].AddCopy(f);
                    if (nb.Y < ymin || nb.Y > ymax || !seen.Add(Key(nb))) continue;
                    Block b = ba.GetBlock(nb, BlockLayersAccess.Solid);
                    if (!FullCube(b) || !passable(b)) continue;            // open, or not the bot's to break
                    queue.Add(nb);
                    depth.Add(depth[i] + 1);
                    if (!Exposed(nb) || skip.Contains(Key(nb)) || Occupied(nb.UpCopy()) || WorkBlocked(nb, forPlayer) != null) continue;
                    double cost = depth[i] + 1 + Math.Sqrt(Sq(nb.X + 0.5 - me.X) + Sq(nb.Y + 0.5 - me.Y) + Sq(nb.Z + 0.5 - me.Z));
                    if (cost < bestCost)
                    {
                        bestCost = cost;
                        best = nb;
                    }
                }
            }
            return best;
        }

        // A block the body is stuck in is always in reach and sight: a player shut in a block hits the one he is in (24.11
        // «Тест-100» e11: Боян, a pillar put up in his cell — every side of his head's block covered, «could not dig out»).
        bool CanHit(BlockPos target) =>
            EyeAt(bot.ServerPos.XYZ).DistanceTo(new Vec3d(target.X + 0.5, target.Y + 0.5, target.Z + 0.5)) <= Reach
            && (InSight(target) || InOwnBody(target));

        /// <summary>Steps to a place by one of the block's open sides, where a player would stand to hit it.</summary>
        IEnumerable<object> StepToOpenSide(BlockPos target)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d me = bot.ServerPos.XYZ;
            BlockPos best = null;
            double bestD = double.MaxValue;
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                BlockPos n = target.AddCopy(f);
                if (FullCube(ba.GetBlock(n, BlockLayersAccess.Solid))) continue;
                foreach (int dy in new[] { 0, -1, 1 })                  // the block at feet, head or floor height
                {
                    BlockPos feet = n.AddCopy(0, dy, 0);
                    if (!Standable(feet)) continue;
                    double d = Sq(feet.X + 0.5 - me.X) + Sq(feet.Y - me.Y) + Sq(feet.Z + 0.5 - me.Z);
                    if (d < bestD)
                    {
                        bestD = d;
                        best = feet;
                    }
                }
            }
            if (best == null) yield break;
            IEnumerator<object> walk = WalkTo(new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5), 0.7).GetEnumerator();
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

        // Occupied() deliberately includes the neighbouring height for placing blocks. Mining needs the
        // actual top surface: soft ground INSIDE a buried bot's body must remain diggable (Pits.cs).
        bool FeetOnBlock(BlockPos target, Vec3d feet)
        {
            if ((int)Math.Floor(feet.X) != target.X || (int)Math.Floor(feet.Z) != target.Z) return false;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] boxes = ba.GetBlock(target, BlockLayersAccess.Solid).GetCollisionBoxes(ba, target);
            if (boxes == null) return false;
            foreach (Cuboidf box in boxes)
                if (feet.X - target.X >= box.X1 && feet.X - target.X <= box.X2
                    && feet.Z - target.Z >= box.Z1 && feet.Z - target.Z <= box.Z2
                    && feet.Y >= target.Y + box.Y2 - 0.1 && feet.Y <= target.Y + box.Y2 + 0.2) return true;
            return false;
        }

        bool MiningFootingOccupied(BlockPos target, bool selfAllowed = false)
        {
            if (!selfAllowed && FeetOnBlock(target, bot.ServerPos.XYZ)) return true;
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
                if (p.Entity != null && FeetOnBlock(target, p.Entity.ServerPos.XYZ)) return true;
            foreach (Entity e in sapi.World.GetEntitiesAround(MidOf(target), 2, 3, x => x is EntityPlayerBot && x.Alive && x != bot))
                if (FeetOnBlock(target, e.ServerPos.XYZ)) return true;
            return false;
        }

        /// <summary>
        /// Approaches a visible block, equips its tool, swings and breaks it without removing anyone's footing.
        /// outcome[0]: why this block was left; outcome[1]: why digging must stop (tool, bag). underFeet: the block the bot
        /// itself stands on, dug from where it stands so as to drop a block (its own steps, Steps.cs) — anyone else on it still stops it.
        /// </summary>
        IEnumerable<object> DigBlock(BlockPos target, string[] outcome, System.Func<string> guard = null, bool underFeet = false, BreakWhy why = BreakWhy.Work)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // The one guard every dig passes (BreakGuard.cs): asked before the walk there, so the refusal comes before the trip,
            // and again before the last hit.
            string no = BreakRefusal(target, why);
            if (no != null) { outcome[0] = no; BreakRefusedSay(no); yield break; }
            // As a player: hit it from where one stands if it is in sight and reach; else step up to an open side of
            // it; else walk closer by any way there is. Never into the rock itself.
            if (!CanHit(target))
            {
                foreach (object s in StepToOpenSide(target)) yield return s;
            }
            if (!CanHit(target))
            {
                string fail = null;
                IEnumerator<object> walk = ReachFor(target).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                if (!CanHit(target))
                {
                    // Where the way led it is not to be had (a roof from under it, a wall top from outside): a spot round
                    // it to stand on, from which it is within reach and in sight, as a player looks for one.
                    foreach (object s in StandToHit(target)) yield return s;
                }
                if (!CanHit(target))
                {
                    outcome[0] = fail ?? (InSight(target) ? "out of reach" : "can't see it from where I stand");
                    yield break;
                }
            }
            // Replacing garden ground requires a real step aside, including when
            // the approach ended on that cell. Keep the guard active for everyone else.
            if (!underFeet && FeetOnBlock(target, bot.ServerPos.XYZ))
            {
                foreach (object s in StandToHit(target, true)) yield return s;
            }
            SettleFalling(MidOf(target), 8);                             // an old slide hanging over the place lands first
            Block block = ba.GetBlock(target);
            if (block.Id == 0) yield break;
            if (MiningFootingOccupied(target, underFeet)) { outcome[0] = "someone stands on this block; cannot dig away their footing"; yield break; }
            // Snow or a shallow bed of gravel on it: off first, from the top (Loose.cs), not into the pit.
            List<BlockPos> cover = LooseCover(target);
            foreach (BlockPos c in cover)
            {
                Block lying = ba.GetBlock(c, BlockLayersAccess.Solid);
                if (!Loose(lying)) continue;
                bool snow = lying.BlockMaterial == EnumBlockMaterial.Snow;
                var o = new string[3];
                if (snow && CanHit(c))
                {
                    foreach (object s in BrushSnow(c)) yield return s;
                }
                else
                {
                    foreach (object s in DigBlock(c, o, null, false, why)) yield return s;
                }
                if (o[1] != null) { outcome[1] = o[1]; yield break; }
                if (!snow && Loose(ba.GetBlock(c, BlockLayersAccess.Solid)))
                {
                    outcome[0] = "loose " + lying.Code.ToShortString() + " lies on it at " + P(c) + "; it must come off from the top first"
                        + (o[0] != null ? " (" + o[0] + ")" : "");
                    yield break;
                }
            }
            if (cover.Count > 0)
            {
                block = ba.GetBlock(target);
                if (block.Id == 0) yield break;
                if (!CanHit(target))
                {
                    foreach (object s in StandToHit(target, guard != null)) yield return s;
                    if (!CanHit(target)) { outcome[0] = "out of reach after clearing what lay on it"; yield break; }
                }
            }
            string refusal = BreakRefusal(target, why) ?? (guard == null ? null : guard());
            if (refusal != null) { outcome[0] = refusal; BreakRefusedSay(refusal); yield break; }
            EnumTool? kind = ToolFor(block);
            ItemSlot hand = bot.RightHandItemSlot;
            if (kind != null)
            {
                EquipLeast(kind.Value, block.RequiredMiningTier);
                hand = bot.RightHandItemSlot;
            }
            int tier = hand.Empty ? 0 : hand.Itemstack.Collectible.GetToolTier(hand);
            if (block.RequiredMiningTier > tier && kind != null)
            {
                // The tool broke on the way (or there was none at hand): another one, as a player reaches for a spare —
                // the bag, the ground nearby, the chests within 16 m.
                IEnumerator<object> spare = Fetch(kind.Value.ToString().ToLowerInvariant()).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!spare.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;
                    }
                    yield return spare.Current;
                }
                hand = bot.RightHandItemSlot;
                tier = hand.Empty || !IsToolOf(hand.Itemstack, kind.Value) ? 0 : hand.Itemstack.Collectible.GetToolTier(hand);
                if (block.RequiredMiningTier <= tier && !CanHit(target))
                {
                    foreach (object s in StandToHit(target, guard != null)) yield return s;          // the spare was fetched from afar
                }
            }
            if (block.RequiredMiningTier > tier)
            {
                outcome[1] = (hand.Empty ? "bare hands are" : "my " + CodeOf(hand) + " is") + " too weak for " + block.Code.ToShortString()
                    + " (tier " + tier + ", needs " + block.RequiredMiningTier + (kind != null ? ", a " + kind.Value.ToString().ToLowerInvariant() : "") + ")";
                yield break;
            }
            if (!CanHit(target))
            {
                outcome[0] = "out of reach after fetching a tool";        // the pass comes back to it
                yield break;
            }
            var aim = new Vec3d(target.X + 0.5, target.Y + 0.5, target.Z + 0.5);
            var sel = new BlockSelection { Position = target.Copy(), Face = FaceTowardsBot(target, bot.ServerPos.XYZ), HitPosition = new Vec3d(0.5, 0.5, 0.5) };
            float resistance = block.GetResistance(ba, target);
            float total = resistance / Math.Max(0.1f, hand.Empty ? 1f : MiningSpeedOf(hand, sel, block));
            if (total > 60) { outcome[1] = block.Code.ToShortString() + " would take me " + N(total) + " s a block with " + (hand.Empty ? "bare hands" : CodeOf(hand)); yield break; }
            double until = Seconds + total, nextHit = 0, nextCrack = 0;
            AssetLocation hitSound = block.BlockMaterial == EnumBlockMaterial.Wood ? ChopSound
                : kind == EnumTool.Pickaxe ? PickHitSound : DirtSound;
            // The swing comes with the held item's hit animation; playerbot.json lacks some (the pickaxe's), those
            // the bot starts itself with full metadata, at the speed the player's config gives them.
            string swing = hand.Empty ? null : hand.Itemstack.Collectible.GetHeldTpHitAnimation(hand, bot);
            bool adHoc = swing != null && Array.IndexOf(AdHocAnims, swing) >= 0;
            try
            {
                bot.ServerControls.LeftMouseDown = true;        // the swing, for everyone around
                if (adHoc) PlayAnim(swing, 2f);
                while (Seconds < until)
                {
                    FaceTowards(aim);
                    if (Seconds >= nextHit)
                    {
                        nextHit = Seconds + 0.5;
                        sapi.World.PlaySoundAt(hitSound, aim.X, aim.Y, aim.Z, null, true, 24, 0.8f);
                        sapi.World.SpawnCubeParticles(target, aim, 0.3f, 4, 0.5f);
                    }
                    if (Seconds >= nextCrack)
                    {
                        nextCrack = Seconds + 0.4;
                        ba.DamageBlock(target, sel.Face, (float)(resistance * 0.4 / total));
                    }
                    yield return 0.1;
                }
            }
            finally
            {
                if (bot != null)
                {
                    bot.ServerControls.LeftMouseDown = false;
                    if (adHoc) StopAnim(swing);
                }
            }
            Block now = ba.GetBlock(target);
            if (!SameUnderSnow(now, block)) { outcome[0] = "someone else broke it first"; yield break; }
            block = now;                                                  // snow may have settled on it meanwhile
            if (MiningFootingOccupied(target, underFeet)) { outcome[0] = "someone stands on this block; cannot dig away their footing"; yield break; }
            refusal = BreakRefusal(target, why) ?? (guard == null ? null : guard());
            if (refusal != null) { outcome[0] = refusal; BreakRefusedSay(refusal); yield break; }
            if (block is BlockMicroBlock)
            {
                // A chiseled block's own break reads the breaker's game mode (TryToRemoveSoilFirst) and throws without a
                // player (14.10 road 607 on a ruin's chiseled stone): what it does for a survival player — its drops
                // (GetDrops spawns the stones by volume itself) and air.
                ItemStack[] drops = block.GetDrops(sapi.World, target, null);
                if (drops != null)
                    foreach (ItemStack s in drops)
                        if (s != null) sapi.World.SpawnItemEntity(s, new Vec3d(target.X + .5, target.Y + .5, target.Z + .5));
                ba.SetBlock(0, target);
            }
            else block.OnBlockBroken(sapi.World, target, null);          // the game: drops, cave-ins; one block only
            // What grew or lay on it and needs it under (tall grass, a flower, a sapling, snow): the game's neighbour
            // update, as after a player's dig — it comes off (13.10: «вскапывают землю без уничтожения травы
            // сверху, в карьере около базы очень много травы в воздухе» — 318 tufts over the quarry's dug layer; the
            // game's OnBlockBroken only sets the block, the update is the world's after a player). Loose ground above
            // (gravel, sand) is left as the dig left it before: its slides are the digging work's own concern.
            BlockPos over = target.UpCopy();
            Block up = ba.GetBlock(over);
            if (up.Id != 0 && (up.BlockMaterial == EnumBlockMaterial.Plant || up.BlockMaterial == EnumBlockMaterial.Snow) && !(up is BlockLeaves) && !Loose(up))
            {
                try { up.OnNeighbourBlockChange(sapi.World, over, target); }
                catch (Exception e) { Log("dig: the " + up.Code.ToShortString() + " over " + P(target) + " did not take the change (" + e.Message + ")"); }
            }
            hand = bot.RightHandItemSlot;
            if (!hand.Empty)
            {
                EnumItemDamageSource[] by = hand.Itemstack.Collectible.DamagedBy;
                string had = CodeOf(hand);
                if (by != null && Array.IndexOf(by, EnumItemDamageSource.BlockBreaking) >= 0) hand.Itemstack.Collectible.DamageItem(sapi.World, bot, hand);
                hand.MarkDirty();
                SyncGear();
                if (hand.Empty) Progress("my " + had + " broke");
            }
            yield return 0.4;                                            // let the stones fall
            // Loose ground and snow beside and above: the change a player's break gives them, and the slides land even
            // with no player near (Loose.cs).
            foreach (object s in LooseAfter(target)) yield return s;
        }

        /// <summary>Ids of items lying around before work starts: what falls later is the bot's to gather.</summary>
        HashSet<long> LyingAround(Vec3d around, int r)
        {
            var ids = new HashSet<long>();
            foreach (EntityItem ei in GroundItems(around, r, Matcher("all"))) ids.Add(ei.EntityId);
            return ids;
        }

        /// <summary>
        /// Gathers what fell during the work (items that were not lying there before), nearest first, as a player
        /// picks up after digging rather than running after every stone; outcome[1] is set when the bag is full.
        /// </summary>
        /// <summary>
        /// What fell round a work gathered up. wanted: the work's own stuff (a dig for soil — `only=soil-…`, the kiln's roof
        /// earth) is taken however few slots are left; SweepSkips lets only incidental dirt lie (09.11 «Житница» №81: a
        /// `digup soil-` with 15 of 16 slots taken «dug 4 of 4; got nothing», the soil left lying, and the kiln's roof dig
        /// «no more ground to dig near»).
        /// </summary>
        IEnumerable<object> SweepUp(HashSet<long> before, Vec3d around, int r, string[] outcome, System.Func<ItemStack, bool> wanted = null)
        {
            for (int guard = 0; guard < 64; guard++)
            {
                EntityItem next = null;
                double best = double.MaxValue;
                Vec3d me = bot.ServerPos.XYZ;
                foreach (EntityItem ei in GroundItems(around, r, Matcher("all")))
                {
                    if (before.Contains(ei.EntityId) || ei.ServerPos.Y > me.Y + 2.5) continue;
                    if (SweepSkips(ei.Itemstack) && (wanted == null || !wanted(ei.Itemstack))) continue;
                    double d = Sq(ei.ServerPos.X - me.X) + Sq(ei.ServerPos.Y - me.Y) + Sq(ei.ServerPos.Z - me.Z);
                    if (d < best)
                    {
                        best = d;
                        next = ei;
                    }
                }
                if (next == null) yield break;
                before.Add(next.EntityId);
                bool full = false;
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
                        break;
                    }
                    yield return take.Current;
                }
                if (full) { outcome[1] = "my bag is full"; yield break; }
            }
        }

        /// <summary>What the bag holds, by item code.</summary>
        Dictionary<string, int> Carried()
        {
            var d = new Dictionary<string, int>();
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty) continue;
                string c = CodeOf(bag[i]);
                int k;
                d.TryGetValue(c, out k);
                d[c] = k + bag[i].StackSize;
            }
            return d;
        }

        /// <summary>What came into the bag since then (picked up on purpose or on the way).</summary>
        string Gained(Dictionary<string, int> before)
        {
            var plus = new Dictionary<string, int>();
            foreach (var kv in Carried())
            {
                int was;
                before.TryGetValue(kv.Key, out was);
                if (kv.Value > was) plus[kv.Key] = kv.Value - was;
            }
            return plus.Count == 0 ? "nothing" : Summary(plus);
        }
    }
}
