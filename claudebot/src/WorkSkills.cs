using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Work done with tools, timed and animated like a player's: felling a tree with an axe (the game's own
    /// felling, the same time a player needs), tilling soil with a hoe (the game's tilling, redone without
    /// a player because the game's DoTill insists on one).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>
        /// Why the bot must not break or change a block here, or null. With no player behind it the game would
        /// skip land claims and reinforcement, so the bot checks them itself, on behalf of the player it works for.
        /// </summary>
        string WorkBlocked(BlockPos pos, string forPlayer)
        {
            LandClaim[] claims = sapi.World.Claims.Get(pos);
            if (claims != null && claims.Length > 0)
            {
                IPlayer p = PlayerByName(forPlayer);
                if (p == null) return P(pos) + " is in " + claims[0].LastKnownOwnerName + "'s claim (say for whom I work: for=PlayerName)";
                if (sapi.World.Claims.TestAccess(p, pos, EnumBlockAccessFlags.BuildOrBreak) != EnumWorldAccessResponse.Granted)
                {
                    return p.PlayerName + " may not dig at " + P(pos) + " (" + claims[0].LastKnownOwnerName + "'s claim)";
                }
            }
            ModSystemBlockReinforcement rein = sapi.ModLoader.GetModSystem<ModSystemBlockReinforcement>();
            if (rein != null && rein.IsReinforced(pos)) return "the block at " + P(pos) + " is reinforced";
            return null;
        }

        string ForPlayer(JObject o) => (string)o["for"] ?? talkPartner;

        static BlockFacing FaceTowardsBot(BlockPos pos, Vec3d botPos)
        {
            double dx = botPos.X - (pos.X + 0.5), dz = botPos.Z - (pos.Z + 0.5);
            if (Math.Abs(dx) > Math.Abs(dz)) return dx > 0 ? BlockFacing.EAST : BlockFacing.WEST;
            return dz > 0 ? BlockFacing.SOUTH : BlockFacing.NORTH;
        }

        // ---- trees ----

        /// <summary>Part of a natural tree the axe fells (placed logs have no felling group).</summary>
        static bool IsTreeWood(Block b)
        {
            if (b == null || b.Id == 0 || b.Attributes == null || b.BlockMaterial != EnumBlockMaterial.Wood) return false;
            if (b.Attributes["treeFellingGroupCode"].AsString(null) == null) return false;
            return b.Attributes["treeFellingGroupSpreadIndex"].AsInt(0) >= 2;
        }

        /// <summary>A fruit tree (1.22 fruittree-stem/branch, felling group "fruittree"): an orchard, not a grove. Its
        /// foliage drops nothing (fruittreefoliage.json drops: []), so stripping it gives no sticks and only bares the
        /// tree (15.10: «нпс не должны пытаться искать палки на плодовых деревьях» — Аве stripped one by the
        /// village centre for a knife haft).</summary>
        static bool IsFruitTree(Block b) => b != null && b.Attributes != null && b.Attributes["treeFellingGroupCode"].AsString(null) == "fruittree";

        /// <summary>
        /// Nearest trunk foot: a tree log standing on the ground that the axe would fell with a crown (no fruit trees).
        /// For timber (`grown`) a grown tree is taken before a young one: a young oak is one log under a branchy crown
        /// (leavesbranchy-grown1-oak right over it) and gives one log. A foot right at the named spot is still that tree.
        /// 17.10 (e191): Клод felled the young oaks at 511791 116 511856 and 511768 116 511854 for 1 log each, while
        /// the grown grove at 511830 115 511822 (five logs and more a trunk) stood 40 m off.
        /// </summary>
        BlockPos FindTreeBase(Vec3d center, int r, string wood = null, HashSet<long> skip = null, bool grown = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            List<BlockPos> logs = FindBlocks(center, r, 10, b => IsTreeWood(b) && !IsFruitTree(b) && (wood == null || b.Code.Path.Contains(wood)), 600);
            var feet = new List<BlockPos>();
            foreach (BlockPos p in logs)
            {
                if (skip != null && skip.Contains(Key(p))) continue;
                Block below = ba.GetBlock(p.DownCopy());
                if (IsTreeWood(below) || below.Id == 0 || below.BlockMaterial == EnumBlockMaterial.Leaves) continue;
                feet.Add(p);
            }
            feet.Sort((a, b) => TreeDist(a, center).CompareTo(TreeDist(b, center)));
            BlockPos young = null;
            foreach (BlockPos p in feet)
            {
                int resistance, woodTier;
                // A grown log standing on the ground is a trunk, even of a young or already stripped tree.
                if (TreeBlocks(p, out resistance, out woodTier) < 1) continue;
                bool named = TreeDist(p, center) <= 2.25;
                if (!named && TreeFungus(p) != null) continue;         // its fungi grow back only on it (02.11)
                if (!grown || named || TreeLogs(p) >= GrownTreeLogs) return p;
                if (young == null) young = p;
            }
            return young;
        }

        /// <summary>
        /// A tree fungus on the trunk (plant/mushroom-side.json: bracket fungi — dryad's saddle, chicken of the woods,
        /// oyster, reishi… — attached to a log's side, BlockMushroom with a "side"): its code, or null. They fruit again
        /// where they grow and are gone with the tree, so a player leaves such a tree standing and fells the next one
        /// (02.11, «голод как у игрока» п. 10: «грибные деревья не рубить»). Only named outright is it felled.
        /// </summary>
        string TreeFungus(BlockPos foot)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockPos part in TreeParts(foot))
            {
                if (!IsTreeWood(ba.GetBlock(part))) continue;
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    Block b = ba.GetBlock(part.AddCopy(f));
                    if (b is BlockMushroom && b.Variant != null && b.Variant["side"] != null) return b.Code.Path;
                }
            }
            return null;
        }

        /// <summary>Logs a grown tree has at least; fewer is a young tree (one log under the crown).</summary>
        const int GrownTreeLogs = 3;

        /// <summary>Logs (wood blocks) the game's felling would take with the tree at this trunk foot.</summary>
        int TreeLogs(BlockPos foot)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int n = 0;
            foreach (BlockPos p in TreeParts(foot)) if (IsTreeWood(ba.GetBlock(p))) n++;
            return n;
        }

        static double TreeDist(BlockPos p, Vec3d c) => Sq(p.X + 0.5 - c.X) + Sq(p.Z + 0.5 - c.Z) + Sq(p.Y - c.Y) * 0.25;

        ItemAxe anyAxe;
        MethodInfo findTree;

        /// <summary>
        /// How many blocks the game's tree felling would take from pos (ItemAxe.FindTree, called by reflection:
        /// it returns a Stack&lt;BlockPos&gt;, a type the in-game compiler cannot see in API signatures).
        /// </summary>
        int TreeBlocks(BlockPos pos, out int resistance, out int woodTier)
        {
            resistance = 0;
            woodTier = 0;
            if (anyAxe == null) anyAxe = sapi.World.GetItem(new AssetLocation("game:axe-flint")) as ItemAxe;
            if (findTree == null) findTree = typeof(ItemAxe).GetMethod("FindTree");
            if (anyAxe == null || findTree == null) return 0;
            object[] args = { sapi.World, pos, 0, 0 };
            object stack = findTree.Invoke(anyAxe, args);
            resistance = (int)args[2];
            woodTier = (int)args[3];
            System.Collections.ICollection c = stack as System.Collections.ICollection;
            return c == null ? 0 : c.Count;
        }

        static double Sq(double v) => v * v;

        /// <summary>Seconds a player with this axe would need to fell the tree standing at pos.</summary>
        float ChopSeconds(ItemSlot axeSlot, BlockPos pos, out string problem)
        {
            problem = null;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block block = ba.GetBlock(pos);
            var sel = new BlockSelection { Position = pos, Face = BlockFacing.NORTH, HitPosition = new Vec3d(0.5, 0.5, 0.5) };
            CollectibleObject tool = axeSlot.Itemstack.Collectible;
            float speed = tool.GetMiningSpeed(axeSlot.Itemstack, sel, block, null);
            int resistance = 0, woodTier = 0;
            if (tool is ItemAxe)
            {
                TreeBlocks(pos, out resistance, out woodTier);
                if (tool.GetToolTier(axeSlot) < woodTier - 3) problem = "my axe is too weak for this wood (axe tier " + tool.GetToolTier(axeSlot) + ", wood tier " + woodTier + ")";
            }
            float treeFactor = (float)Math.Max(1.0, Math.Sqrt(resistance / 1.45));
            return block.GetResistance(ba, pos) * treeFactor / Math.Max(0.1f, speed);
        }

        static readonly AssetLocation ChopSound = new AssetLocation("game:sounds/block/chop");

        /// <summary>
        /// Within an axe's reach of a trunk, as a player stands to chop: from where the bot is when the trunk is in reach
        /// and sight; else up to it; else, where the walk stops short (a trunk on a ledge two blocks up, 17.10 Клод at
        /// 511860 114: «stuck on the way, 2.15 m left» twice, the tree left), a spot round it in reach and sight (StandToHit).
        /// </summary>
        IEnumerable<object> ReachTrunk(BlockPos trunk)
        {
            if (CanHit(trunk)) yield break;
            TaskFail fail = null;
            using (var walk = WalkTo(new Vec3d(trunk.X + 0.5, trunk.Y, trunk.Z + 0.5), 1.6).GetEnumerator())
            {
                while (true)
                {
                    bool more;
                    try { more = walk.MoveNext(); } catch (TaskFail e) { fail = e; break; }
                    if (!more) break;
                    yield return walk.Current;
                }
            }
            if (fail == null || CanHit(trunk)) yield break;
            foreach (object s in StandToHit(trunk)) yield return s;
            if (!CanHit(trunk)) throw fail;
        }

        IEnumerable<object> ChopTree(BlockPos trunk, JObject forest = null)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block wood = ba.GetBlock(trunk);
            // The one break guard (BreakGuard.cs), before the walk there: a tree in a claim, in someone's yard by his house.
            string refused = BreakRefusal(trunk, BreakWhy.Work);
            if (refused != null) throw new TaskFail(refused);
            Progress("tree " + wood.Code.ToShortString() + " at " + P(trunk));
            foreach (object s in Fetch("axe")) yield return s;
            foreach (object s in ReachTrunk(trunk)) yield return s;
            if (!IsTreeWood(ba.GetBlock(trunk))) throw new TaskFail("the tree at " + P(trunk) + " is gone");
            var aim = new Vec3d(trunk.X + 0.5, trunk.Y + 0.6, trunk.Z + 0.5);
            FaceTowards(aim);
            string problem;
            float total = ChopSeconds(bot.RightHandItemSlot, trunk, out problem);
            if (problem != null) throw new TaskFail(problem);
            Progress("chopping " + wood.Code.ToShortString() + ", about " + N(total) + " s");
            var lyingBefore = new HashSet<long>();
            foreach (EntityItem ei in GroundItems(aim, 12, Matcher("all"))) lyingBefore.Add(ei.EntityId);
            double until = Seconds + total, nextHit = 0, nextCrack = 0;
            float resistance = wood.GetResistance(ba, trunk);
            BlockFacing face = FaceTowardsBot(trunk, bot.ServerPos.XYZ);
            try
            {
                bot.ServerControls.LeftMouseDown = true;        // the axe's chop animation, for everyone around
                while (Seconds < until)
                {
                    if (bot.RightHandItemSlot.Empty) throw new TaskFail("my axe broke");
                    FaceTowards(aim);
                    if (Seconds >= nextHit)
                    {
                        nextHit = Seconds + 0.6;
                        sapi.World.PlaySoundAt(ChopSound, aim.X, aim.Y, aim.Z, null, true, 24, 0.8f);
                        sapi.World.SpawnCubeParticles(trunk, aim, 0.3f, 4, 0.5f);
                    }
                    if (Seconds >= nextCrack)
                    {
                        // The crack decal grows on players' screens just as when they chop themselves.
                        nextCrack = Seconds + 0.4;
                        ba.DamageBlock(trunk, face, (float)(resistance * 0.4 / total));
                    }
                    yield return 0.1;
                }
            }
            finally
            {
                if (bot != null) bot.ServerControls.LeftMouseDown = false;
            }
            ItemSlot axeSlot = bot.RightHandItemSlot;
            if (axeSlot.Empty) throw new TaskFail("my axe broke");
            var sel = new BlockSelection { Position = trunk, Face = BlockFacing.UP, HitPosition = new Vec3d(0.5, 0.5, 0.5) };
            axeSlot.Itemstack.Collectible.OnBlockBrokenWith(sapi.World, bot, axeSlot, sel);     // the game fells the whole tree
            axeSlot.MarkDirty();
            SyncGear();
            // The snow the crown held comes off with it (its leaves' neighbours told, as after a player's felling): with no
            // player near it would hang in the air over the stump; it lands as the game lands it (Loose.cs), as layers on
            // the ground round the tree, the woodcutter standing in them, not buried.
            foreach (object s in LooseSettle(aim, 12, 32)) yield return s;
            if (forest != null)
            {
                forest["phase"] = "collect"; SaveForest(forest);
                yield return 1.5;
                yield break;
            }
            yield return 1.5;                                                                     // let the wood fall
            var got = new Dictionary<string, int>();
            int waits = 0;
            for (int guard = 0; guard < 80; guard++)
            {
                EntityItem next = null;
                foreach (EntityItem ei in GroundItems(aim, 12, Matcher("all")))
                {
                    if (lyingBefore.Contains(ei.EntityId)) continue;
                    // Still up in the air: not now (it may yet fall; below).
                    if (ei.ServerPos.Y > bot.ServerPos.Y + 2.5) continue;
                    lyingBefore.Add(ei.EntityId);
                    next = ei;
                    break;
                }
                if (next == null)
                {
                    // The wood of a tall tree falls from 20 blocks up and takes longer than the 1.5 s waited; with no player
                    // about to see it fall, it hangs there till let down (Settle). Waited for, up to 6 s; what stays up (caught
                    // in a neighbour's crown) is out of reach, as for a player. 12.10: of a pine by the houses one log was
                    // picked up, the rest lay about.
                    bool falling = false;
                    foreach (Entity e in sapi.World.GetEntitiesAround(aim, 12f, 32f, x => x is EntityItem && x.Alive && !lyingBefore.Contains(x.EntityId)))
                    {
                        Settle((EntityItem)e);
                        if (e.ServerPos.Y > bot.ServerPos.Y + 2.5) falling = true;
                    }
                    if (!falling || waits++ >= 6) break;
                    yield return 1.0;
                    continue;
                }
                string code = CodeOf(next.Itemstack);
                int n = next.Itemstack.StackSize;
                bool full = false, failed = false;
                IEnumerator<object> pick = PickUp(next).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!pick.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        if (f.Message.StartsWith("my bag is full")) { full = true; break; }
                        Progress("could not pick up " + code + ": " + f.Message);
                        failed = true;
                        break;
                    }
                    yield return pick.Current;
                }
                if (full) { Progress("my bag is full"); break; }
                if (failed) continue;
                int c;
                got.TryGetValue(code, out c);
                got[code] = c + n;
            }
            string picked = got.Count == 0 ? "nothing" : Summary(got);
            if (IsTreeWood(ba.GetBlock(trunk)))
            {
                // A worn axe breaks part way through a big tree: the game stops felling there and the trunk stays.
                throw new TaskFail((axeSlot.Empty ? "my axe broke part way through" : "the tree did not fall") + ": the trunk at "
                    + P(trunk) + " still stands; picked up " + picked + "; " + CarriedText());
            }
            job.Status = "felled the " + wood.Code.ToShortString() + " tree at " + P(trunk) + "; picked up "
                + picked + "; " + CarriedText();
        }

        // ---- tilling ----

        static bool IsClearablePlant(Block b)
        {
            string p = b.Code == null ? "" : b.Code.Path;
            return p.StartsWith("tallgrass") || p.StartsWith("flower") || p.StartsWith("fern") || p.StartsWith("snowlayer");
        }

        /// <summary>Soil blocks to till in an area or cell list, in a serpentine walking order; reasons for the rest.</summary>
        List<BlockPos> TillCells(JObject o, out string skipped)
        {
            var cols = new List<int[]>();
            if (o["area"] is JArray a && a.Count >= 4)
            {
                int x1 = Math.Min((int)a[0], (int)a[2]), x2 = Math.Max((int)a[0], (int)a[2]);
                int z1 = Math.Min((int)a[1], (int)a[3]), z2 = Math.Max((int)a[1], (int)a[3]);
                if ((x2 - x1 + 1) * (z2 - z1 + 1) > 400) throw new TaskFail("area too large (at most 400 cells at once)");
                for (int z = z1; z <= z2; z++)
                {
                    bool back = (z - z1) % 2 == 1;
                    for (int i = 0; i <= x2 - x1; i++) cols.Add(new[] { back ? x2 - i : x1 + i, z });
                }
            }
            else if (o["cells"] is JArray c)
            {
                foreach (JToken t in c) cols.Add(new[] { (int)t[0], (int)t[1] });
            }
            else throw new TaskFail("which cells? give area=x1,z1,x2,z2 or cells=[[x,z],...]");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var list = new List<BlockPos>();
            int farmland = 0, notSoil = 0, covered = 0;
            foreach (int[] xz in cols)
            {
                int gy;
                char ch = Classify(xz[0], xz[1], out gy);
                var p = new BlockPos(xz[0], gy, xz[1], 0);
                Block b = ba.GetBlock(p);
                if (ch == 'f' || ch == 'c') { farmland++; continue; }
                if (b.Code == null || !b.Code.PathStartsWith("soil")) { notSoil++; continue; }
                Block above = ba.GetBlock(p.UpCopy());
                if (above.Id != 0 && !IsClearablePlant(above)) { covered++; continue; }
                list.Add(p);
            }
            skipped = "";
            if (farmland > 0) skipped += ", " + farmland + " already farmland";
            if (notSoil > 0) skipped += ", " + notSoil + " not soil";
            if (covered > 0) skipped += ", " + covered + " covered by something";
            return list;
        }

        /// <summary>The game's tilling (ItemHoe.DoTill) for a non-player: farmland keeps the soil's nutrients.</summary>
        bool TillOne(BlockPos pos)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block soil = ba.GetBlock(pos);
            if (soil.Code == null || !soil.Code.PathStartsWith("soil")) return false;
            Block farmland = sapi.World.GetBlock(new AssetLocation("farmland-dry-" + soil.LastCodePart(1)));
            if (farmland == null) return false;
            TreeAttribute nutrients = null;
            var bsn = ba.GetBlockEntity(pos) as BlockEntitySoilNutrition;
            if (bsn != null)
            {
                nutrients = new TreeAttribute();
                bsn.ToTreeAttributes(nutrients);
            }
            if (soil.Sounds != null) sapi.World.PlaySoundAt(soil.Sounds.Place, pos, 0.4);
            ba.SetBlock(farmland.BlockId, pos);
            ItemSlot hoe = bot.RightHandItemSlot;
            if (!hoe.Empty)
            {
                hoe.Itemstack.Collectible.DamageItem(sapi.World, bot, hoe);
                if (hoe.Empty) sapi.World.PlaySoundAt(new AssetLocation("game:sounds/effect/toolbreak"), bot);
                hoe.MarkDirty();
                SyncGear();
            }
            var bef = ba.GetBlockEntity(pos) as BlockEntityFarmland;
            if (bef != null) bef.OnCreatedFromSoil(soil, nutrients);
            ba.MarkBlockDirty(pos);
            return true;
        }

        IEnumerable<object> TillSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string skipped;
            List<BlockPos> cells = TillCells(o, out skipped);
            string forPlayer = ForPlayer(o);
            int claimed = 0;
            string claimWhy = null;
            for (int i = cells.Count - 1; i >= 0; i--)
            {
                string why = WorkBlocked(cells[i], forPlayer);
                if (why == null) continue;
                claimWhy = why;
                claimed++;
                cells.RemoveAt(i);
            }
            if (claimed > 0) skipped += ", " + claimed + " not allowed (" + claimWhy + ")";
            if (cells.Count == 0) throw new TaskFail("nothing to till" + skipped);
            int done = 0;
            foreach (BlockPos pos in cells)
            {
                if (bot.RightHandItemSlot.Empty || bot.RightHandItemSlot.Itemstack.Collectible.Tool != EnumTool.Hoe)
                {
                    foreach (object s in Fetch("hoe")) yield return s;
                }
                Block soil = ba.GetBlock(pos);
                if (soil.Code == null || !soil.Code.PathStartsWith("soil")) continue;     // changed meanwhile
                foreach (object s in WalkTo(new Vec3d(pos.X + 0.5, pos.Y + 1, pos.Z + 0.5), 1.7)) yield return s;
                var aim = new Vec3d(pos.X + 0.5, pos.Y + 1.0, pos.Z + 0.5);
                FaceTowards(aim);
                BlockPos above = pos.UpCopy();
                Block ab = ba.GetBlock(above);
                if (ab.Id != 0)
                {
                    if (!IsClearablePlant(ab)) continue;
                    try
                    {
                        bot.ServerControls.LeftMouseDown = true;        // pulls the grass out first, as a player has to
                        yield return 0.4;
                    }
                    finally
                    {
                        if (bot != null) bot.ServerControls.LeftMouseDown = false;
                    }
                    ba.BreakBlock(above, null);
                    yield return 0.2;
                }
                double t0 = Seconds;
                bool tilled = false;
                try
                {
                    // The bot's config lacks the hoe animation, the shape has it: started with full metadata.
                    PlayAnim("hoe");
                    while (Seconds - t0 < 1.0)
                    {
                        double t = Seconds - t0;
                        if (t > 0.35 && t < 0.87) sapi.World.SpawnCubeParticles(pos, aim, 0.25f, 3, 0.5f);
                        if (!tilled && t > 0.6) tilled = TillOne(pos);
                        yield return 0.1;
                    }
                }
                finally
                {
                    StopAnim("hoe");
                }
                if (tilled) done++;
                Progress("tilled " + done + " of " + cells.Count);
                yield return 0.15;
            }
            job.Status = "tilled " + done + " of " + cells.Count + " cells" + skipped;
        }
    }
}
