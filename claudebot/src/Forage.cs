using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// forage: food from the wild as a player gathers it in the stone age. Ripe berry bushes (1.22 fruiting bushes: the
    /// game's own ConsumeOnePortion, the way animals eat from them, drops the berries and leaves the bush to fruit again;
    /// the older harvestable bushes: their harvested stacks, the bush turned to its picked block), edible mushrooms (no
    /// poisonous one: a mushroom's own nutrition says its health), and wild crops at their last stage (not on farmland).
    /// Only what fell from the plant just picked is gathered up.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        enum ForageKind { Bush, Harvestable, Mushroom, Crop, Tree }

        /// <summary>How far beyond its circle forage walks to the plants by itself.</summary>
        const int ForageWalkMax = 128;

        static FieldInfo harvestedBlockField, exchangeBlockField, fruitHarvestedField;

        /// <summary>Ripe foliage of a fruit tree (1.22: apples, cherries, pears, peaches… on BlockEntityFruitTreePart).</summary>
        bool RipeFruit(BlockPos p)
        {
            var be = sapi.World.BlockAccessor.GetBlockEntity(p) as BlockEntityFruitTreePart;
            return be != null && be.FoliageState == EnumFoliageState.Ripe && be.PartType != EnumTreePartType.Stem;
        }

        /// <summary>
        /// A ripe fruit tree picked as its OnBlockInteractStop does it for a player — which hands the fruit to the player and
        /// cannot be called without one: the foliage plain again and marked harvested (else a reload shows it ripe once
        /// more), the fruit of its kind into the bag (13.10: «Аве, а ты умеешь собирать ресурсы из плодовых
        /// деревьев?» — no, she could not).
        /// </summary>
        void HarvestFruit(BlockPos at)
        {
            var be = sapi.World.BlockAccessor.GetBlockEntity(at) as BlockEntityFruitTreePart;
            if (be == null || be.FoliageState != EnumFoliageState.Ripe || be.PartType == EnumTreePartType.Stem) return;
            // What it gives first: a tree of a kind unknown leaves its fruit on it rather than lose them.
            string branchCode = be.Block.Attributes == null ? null : be.Block.Attributes["branchBlock"].AsString(null);
            Block branch = branchCode == null ? null : sapi.World.GetBlock(AssetLocation.Create(branchCode, be.Block.Code.Domain));
            BlockDropItemStack[] fruit = FruitStacks(branch, be.TreeType);
            if (fruit == null) throw new TaskFail("do not know what the " + (be.TreeType ?? "?") + " tree at " + P(at) + " gives: left it be");
            be.FoliageState = EnumFoliageState.Plain;
            if (fruitHarvestedField == null)
                fruitHarvestedField = typeof(BlockEntityFruitTreePart).GetField("harvested", BindingFlags.NonPublic | BindingFlags.Instance);
            if (fruitHarvestedField != null) fruitHarvestedField.SetValue(be, true);
            be.MarkDirty(true);
            foreach (BlockDropItemStack d in fruit)
            {
                ItemStack st = d == null ? null : d.GetNextItemStack(1f);
                if (st == null) continue;
                ItemStack rest = PutInBag(st);
                if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.AddCopy(0, 0.5, 0));
                if (d.LastDrop) break;
            }
        }

        /// <summary>The fruit a tree's kind gives (BlockFruitTreeBranch.TypeProps[kind].FruitStacks), through reflection:
        /// the mod's compiler does not see the API's Dictionary.</summary>
        static BlockDropItemStack[] FruitStacks(Block branch, string kind)
        {
            if (branch == null || kind == null) return null;
            FieldInfo tp = branch.GetType().GetField("TypeProps");
            object props = tp == null ? null : tp.GetValue(branch);
            if (props == null) return null;
            MethodInfo tryGet = props.GetType().GetMethod("TryGetValue");
            object[] args = { kind, null };
            if (tryGet == null || !(bool)tryGet.Invoke(props, args) || args[1] == null) return null;
            FieldInfo fs = args[1].GetType().GetField("FruitStacks");
            return fs == null ? null : fs.GetValue(args[1]) as BlockDropItemStack[];
        }

        /// <summary>A mushroom one may eat: its own nutrition, not poisonous.</summary>
        static bool EdibleMushroom(Block b)
        {
            if (!(b is BlockMushroom)) return false;
            FoodNutritionProperties np = b.NutritionProps;
            return np != null && np.Satiety > 0 && np.Health >= 0;
        }

        /// <summary>What kind of forage a block is now (ripe, last stage...), or null.</summary>
        ForageKind? ForageAt(BlockPos p, Block b, bool berries, bool mushrooms, bool crops, bool resin = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (resin)
            {
                // Resin off a pine's or an acacia's trunk (log-resin-*: a right click by hand, BlockBehaviorHarvestable; it
                // grows back in 7 days): the carpenter's, for glue and the machines (11.10).
                BlockBehaviorHarvestable rh = b.GetBehavior<BlockBehaviorHarvestable>();
                if (rh != null && rh.harvestedStacks != null && rh.harvestedStacks.Length > 0 && !rh.Tool.HasValue)
                {
                    ItemStack rs = rh.harvestedStacks[0].ResolvedItemstack;
                    if (rs != null && rs.Collectible.Code.Path.StartsWith("resin")) return ForageKind.Harvestable;
                }
                if (!berries && !mushrooms && !crops) return null;
            }
            if (berries && b is BlockFruitTreePart) return RipeFruit(p) ? ForageKind.Tree : (ForageKind?)null;
            if (berries && b.HasBehavior<BlockBehaviorFruitingBush>())
            {
                BlockEntity be = ba.GetBlockEntity(p);
                BEBehaviorFruitingBush fb = be == null ? null : be.GetBehavior<BEBehaviorFruitingBush>();
                if (fb != null && fb.BState != null && fb.BState.Growthstate == EnumFruitingBushGrowthState.Ripe) return ForageKind.Bush;
                return null;
            }
            if (berries)
            {
                BlockBehaviorHarvestable h = b.GetBehavior<BlockBehaviorHarvestable>();
                if (h != null && h.harvestedStacks != null && h.harvestedStacks.Length > 0 && !h.Tool.HasValue)
                {
                    ItemStack st = h.harvestedStacks[0].ResolvedItemstack;
                    if (st != null && st.Collectible.NutritionProps != null && st.Collectible.NutritionProps.Health >= 0) return ForageKind.Harvestable;
                }
            }
            if (mushrooms && EdibleMushroom(b)) return ForageKind.Mushroom;
            if (crops)
            {
                var crop = b as BlockCrop;
                if (crop != null && crop.CropProps != null && crop.CurrentCropStage >= crop.CropProps.GrowthStages
                    && !(ba.GetBlock(p.DownCopy()) is BlockFarmland)) return ForageKind.Crop;
            }
            return null;
        }

        /// <summary>
        /// forage [what=berry|fruit|mushroom|crop|all] [x= z= | …] [r=24] [n=12]: gathers from up to n plants within r of the
        /// place (the bot by default), nearest first; plants it cannot get to are passed by.
        /// </summary>
        IEnumerable<object> ForageSkill(JObject o)
        {
            string what = ((string)o["what"] ?? "all").ToLowerInvariant();
            bool all = what == "all" || what == "food";
            bool berries = all || what.StartsWith("berr") || what.StartsWith("fruit") || what.StartsWith("bush") || what.StartsWith("tree");
            bool mushrooms = all || what.StartsWith("mushroom");
            bool crops = all || what.StartsWith("crop");
            bool resin = what.StartsWith("resin");
            if (!berries && !mushrooms && !crops && !resin) throw new TaskFail("what=berry|mushroom|crop|all|resin");
            int r = Math.Max(4, Math.Min(48, (int?)o["r"] ?? 24));
            int n = Math.Max(1, Math.Min(64, (int?)o["n"] ?? 12));
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            string forPlayer = ForPlayer(o);
            int cx = (int)Math.Floor(center.X), cz = (int)Math.Floor(center.Z);
            // A place far off is walked to first, as a player would: 17.10 Богумила stood at the player's base and was sent to
            // forage round her village 7 km away — the scan round the bot (r + that distance) read a square 14 km wide in one
            // tick and the server hung 146 s, twice.
            double away = HorizDist(bot.ServerPos.XYZ, center);
            if (away > r + ForageWalkMax)
                throw new TaskFail("that place is " + (int)away + " m away (more than " + (r + ForageWalkMax) + "): go there first (goto), then forage");
            for (int i = 0; i < 40 && LoadArea(cx - r, cz - r, cx + r, cz + r) > 0; i++) yield return 0.25;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // The ground of a column that was not loaded when the order came (TargetOf read it empty: height 1, e48
            // «nothing to forage within 32 m of 48873 1 60708») is read again now that the area is there.
            if (o["y"] == null && o["pos"] == null && o["player"] == null && o["x"] != null) center = TargetOf(o);
            // Outside the circle the plants are looked for round its centre (its ground where no height was given).
            double scanY = o["y"] != null || o["pos"] != null || o["player"] != null ? center.Y : ba.GetTerrainMapheightAt(new BlockPos(cx, 0, cz, 0)) + 1;
            Vec3d scanAt = new Vec3d(center.X, scanY, center.Z);
            var got = new Dictionary<string, int>();
            var tried = new HashSet<long>();
            int plants = 0, missed = 0, unreached = 0;
            System.Func<Block, bool> kinds = b => (berries && (b.HasBehavior<BlockBehaviorFruitingBush>() || b.HasBehavior<BlockBehaviorHarvestable>()
                                                               || b is BlockFruitTreePart))
                || (mushrooms && b is BlockMushroom) || (crops && b is BlockCrop) || (resin && b.HasBehavior<BlockBehaviorHarvestable>());
            while (plants < n)
            {
                // The nearest one to where the bot stands now (it moves from plant to plant).
                BlockPos at = null;
                ForageKind kind = ForageKind.Bush;
                double off = HorizDist(bot.ServerPos.XYZ, center);
                bool inside = off <= r;
                foreach (BlockPos p in FindBlocks(inside ? bot.ServerPos.XYZ : scanAt, inside ? r + (int)Math.Ceiling(off) : r, 8, kinds, 200))
                {
                    if (tried.Contains(Key(p)) || HorizDist(new Vec3d(p.X + 0.5, p.Y, p.Z + 0.5), center) > r) continue;
                    ForageKind? k = ForageAt(p, ba.GetBlock(p), berries, mushrooms, crops, resin);
                    if (k == null) continue;
                    if (WorkBlocked(p, forPlayer) != null) { tried.Add(Key(p)); continue; }
                    at = p;
                    kind = k.Value;
                    break;
                }
                if (at == null) break;
                tried.Add(Key(at));
                string name = ba.GetBlock(at).Code.ToShortString();
                // Up to it, as a player gets within reach and sight of it; one it cannot get to is passed by.
                string fail = null;
                IEnumerator<object> reach = ReachToUse(at).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!reach.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return reach.Current;
                }
                if (fail != null)
                {
                    unreached++;
                    if (++missed >= 5) break;
                    continue;
                }
                missed = 0;
                Block b = ba.GetBlock(at);
                if (ForageAt(at, b, berries, mushrooms, crops, resin) == null) continue;      // someone (an animal) was quicker
                var mid = new Vec3d(at.X + 0.5, at.Y + 0.4, at.Z + 0.5);
                FaceTowards(mid);
                // What lies there already is not ours to gather: only what this plant drops. What it gives is counted in the
                // bag (the bot also takes up things at its feet by itself, as a player walking over them).
                Dictionary<string, int> had = CarriedCounts();
                var before = new HashSet<long>();
                foreach (EntityItem ei in GroundItems(mid, 3, st => true)) before.Add(ei.EntityId);
                if (kind == ForageKind.Bush || kind == ForageKind.Harvestable || kind == ForageKind.Tree)
                {
                    PlayAnim("interactstatic");
                    yield return 1.6;                   // picking, as a player holds the right button on the bush
                    StopAnim("interactstatic");
                    if (kind == ForageKind.Tree) HarvestFruit(at);
                    else if (kind == ForageKind.Bush)
                    {
                        BlockEntity be = ba.GetBlockEntity(at);
                        BEBehaviorFruitingBush fb = be == null ? null : be.GetBehavior<BEBehaviorFruitingBush>();
                        if (fb == null || fb.BState.Growthstate != EnumFruitingBushGrowthState.Ripe) continue;
                        // into the bag as a player's hand takes them (Bushes.cs); the bush fruits again later
                        string full = null;
                        PickBushInto(at, fb, null, ref full);
                    }
                    else HarvestPlant(at, b);
                }
                else
                {
                    PlayAnim("breakhand");
                    yield return 0.8;
                    StopAnim("breakhand");
                    b.OnBlockBroken(sapi.World, at, null);
                }
                plants++;
                yield return 0.3;
                foreach (EntityItem ei in GroundItems(mid, 3, st => true))
                {
                    if (before.Contains(ei.EntityId) || !ei.Alive || ei.Itemstack == null) continue;
                    string bagFull = null;
                    IEnumerator<object> pick = PickUp(ei).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!pick.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            bagFull = f.Message;
                            break;
                        }
                        yield return pick.Current;
                    }
                    if (bagFull != null)
                    {
                        CountNew(had, got);
                        job.Status = "foraged " + (got.Count == 0 ? "nothing" : Summary(got)) + " from " + plants + " plants; stopped: " + bagFull;
                        yield break;
                    }
                }
                CountNew(had, got);
                Progress("foraged " + (got.Count == 0 ? "nothing yet" : Summary(got)) + " (" + name + ")");
            }
            if (plants == 0 && unreached == 0)
            {
                throw new TaskFail("nothing to forage within " + r + " m of " + P(center) + " (" + (berries ? "ripe berries and fruit, " : "")
                    + (mushrooms ? "edible mushrooms, " : "") + (crops ? "ripe wild crops" : "") + ")");
            }
            job.Status = "foraged " + (got.Count == 0 ? "nothing" : Summary(got)) + " from " + plants + " plant" + (plants == 1 ? "" : "s")
                + (unreached > 0 ? "; " + unreached + " out of my reach" : "") + "; " + CarriedText();
        }

        /// <summary>How many of each thing the bot carries (bag and hands).</summary>
        Dictionary<string, int> CarriedCounts()
        {
            var d = new Dictionary<string, int>();
            for (int i = 0; i < bag.Count; i++) if (!bag[i].Empty) Count(d, CodeOf(bag[i]), bag[i].StackSize);
            if (!bot.RightHandItemSlot.Empty) Count(d, CodeOf(bot.RightHandItemSlot), bot.RightHandItemSlot.StackSize);
            if (!bot.LeftHandItemSlot.Empty) Count(d, CodeOf(bot.LeftHandItemSlot), bot.LeftHandItemSlot.StackSize);
            return d;
        }

        /// <summary>What the bot carries now more of than in `had`, added to got.</summary>
        void CountNew(Dictionary<string, int> had, Dictionary<string, int> got)
        {
            foreach (var kv in CarriedCounts())
            {
                int was;
                had.TryGetValue(kv.Key, out was);
                if (kv.Value > was) Count(got, kv.Key, kv.Value - was);
            }
        }

        /// <summary>An older harvestable plant, as BlockBehaviorHarvestable.OnBlockInteractStop does it for a player.</summary>
        void HarvestPlant(BlockPos at, Block b)
        {
            BlockBehaviorHarvestable h = b.GetBehavior<BlockBehaviorHarvestable>();
            if (h == null || h.harvestedStacks == null) return;
            foreach (BlockDropItemStack ds in h.harvestedStacks)
            {
                ItemStack st = ds == null ? null : ds.GetNextItemStack(1f);
                if (st == null) continue;
                // Native OnBlockInteractStop gives the harvest to the player's inventory first.
                // Spawning everything inside a solid resin trunk strands it above walkable ground.
                // ReachToUse has already checked that this plant can be harvested by hand.
                ItemStack rest = PutInBag(st);
                if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.AddCopy(0, 0.3, 0));
            }
            if (harvestedBlockField == null)
            {
                harvestedBlockField = typeof(BlockBehaviorHarvestable).GetField("harvestedBlock", BindingFlags.NonPublic | BindingFlags.Instance);
                exchangeBlockField = typeof(BlockBehaviorHarvestable).GetField("exchangeBlock", BindingFlags.NonPublic | BindingFlags.Instance);
            }
            Block after = harvestedBlockField == null ? null : harvestedBlockField.GetValue(h) as Block;
            bool exchange = exchangeBlockField != null && (bool)exchangeBlockField.GetValue(h);
            if (after != null)
            {
                if (exchange) sapi.World.BlockAccessor.ExchangeBlock(after.BlockId, at);
                else sapi.World.BlockAccessor.SetBlock(after.BlockId, at);
            }
            if (h.harvestingSound != null) sapi.World.PlaySoundAt(h.harvestingSound, at, 0, null);
        }
    }
}
