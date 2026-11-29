using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Fruit trees (1.22: fruittree-cutting/branch/stem and fruittree-foliage, the root's FruitTreeRootBH) worked as an
    /// orchard keeper works them (18.10: «разобраться во всей механике фруктовых деревьев, научить ботов их
    /// собирать, организовывать для этого зоны»). The game's own rules, read from VSSurvivalMod:
    ///  - a tree is one root block (RootOff 0) with FruitTreeRootBH: per fruit kind on it (a graft adds a kind) a state
    ///    Young → (cold below EnterDormancyTemp ≈ −3 °C) EnterDormancy → Dormant, which gathers chill hours at or below
    ///    VernalizationTemp (≈ 2–5 °C, ≈ 250 h) → DormantVernalized → (warm ≥ 15 °C, or > 10 °C for 3 days) Flowering
    ///    (≈ 4.5 d) → Fruiting (≈ 11–23 d) → Ripe (≈ 9–12 d) → Empty, till the cold again. A dormant tree warmed to 20 °C
    ///    before its chill hours wakes Empty: no fruit that year; blossoms caught by the cold at their end give none
    ///    either. Below DieBelowTemp (≈ −20…−28 °C for apples, +3 °C slack when dormant) the tree dies. Evergreens
    ///    (olive, orange, mango…) blossom at a time of year instead. A closed glass room adds 5 °C.
    ///  - the fruit hangs on every foliage and branch block of the tree (not the stem): each ripe block is picked by
    ///    holding the right button 1.1–1.3 s (OnBlockInteractStop) and gives its FruitStacks (apples ≈ 4–6); broken
    ///    while ripe it drops them. A picked block stays plain till next year.
    ///  - a branch broken gives a cutting of its kind (drops fruittree-cutting with the type; a dead one 2 firewood),
    ///    with a tool of tier 1 (requiredMiningTier); a cutting set on soil (Fertility &gt; 0) takes root at its first
    ///    warm growth step (≥ 12 °C, every ≈ 5 days) with CuttingRootingChance (0.4), else it dies; set on the stub a
    ///    removed side branch left (SideGrowth) it is a graft (CuttingGraftChance 0.6) — deciduous on deciduous only.
    ///  - a young tree grows a block every growth step while it is warm, to some 3–4 blocks of trunk and a crown round.
    /// orchard look|pick|cut|plant|graft|clear|site|debug [box=x1,y1,z1,x2,y2,z2 | x= z= r=] …
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int OrchardWalkMax = 160;
        static FieldInfo rootPropsField;

        class FruitTreeInfo
        {
            public BlockPos Root;
            public FruitTreeRootBH RootBh;
            public BlockEntityFruitTreeBranch RootBe;
            public int Parts, Ripe, Stubs, Grafts, DeadGrafts, Trunk;
            public BlockPos Tip;
            public bool Cutting, DeadCutting;
            public string CuttingType;
            public double Chance;
            public List<BlockPos> RipeAt = new List<BlockPos>();
            public List<BlockPos> SideEnds = new List<BlockPos>();
            public List<KeyValuePair<BlockPos, BlockFacing>> StubAt = new List<KeyValuePair<BlockPos, BlockFacing>>();
        }

        /// <summary>The root's fruit kinds and their state (FruitTreeRootBH.propsByType through reflection: the mod's
        /// compiler does not see the API's Dictionary).</summary>
        static List<KeyValuePair<string, FruitTreeProperties>> TreeKinds(FruitTreeRootBH rb)
        {
            var res = new List<KeyValuePair<string, FruitTreeProperties>>();
            if (rb == null) return res;
            if (rootPropsField == null) rootPropsField = typeof(FruitTreeRootBH).GetField("propsByType");
            var all = rootPropsField == null ? null : rootPropsField.GetValue(rb) as System.Collections.IEnumerable;
            if (all == null) return res;
            foreach (object kv in all)
            {
                Type t = kv.GetType();
                string k = t.GetProperty("Key").GetValue(kv, null) as string;
                var v = t.GetProperty("Value").GetValue(kv, null) as FruitTreeProperties;
                if (k != null && v != null) res.Add(new KeyValuePair<string, FruitTreeProperties>(k, v));
            }
            return res;
        }

        /// <summary>A kind's type properties (BlockFruitTreeBranch.TypeProps[kind]) as an object, through reflection.</summary>
        static FruitTreeTypeProperties TypePropsOf(Block branch, string kind)
        {
            if (branch == null || kind == null) return null;
            FieldInfo tp = branch.GetType().GetField("TypeProps");
            object props = tp == null ? null : tp.GetValue(branch);
            if (props == null) return null;
            MethodInfo tryGet = props.GetType().GetMethod("TryGetValue");
            object[] args = { kind, null };
            if (tryGet == null || !(bool)tryGet.Invoke(props, args)) return null;
            return args[1] as FruitTreeTypeProperties;
        }

        Block FruitBranchBlock() => sapi.World.GetBlock(new AssetLocation("game:fruittree-branch"));

        /// <summary>The box the order names: box=x1,y1,z1,x2,y2,z2, or round x= z= (pos=, the bot) with r (12), from a
        /// few blocks under the ground there to the crowns.</summary>
        int[] OrchardBox(JObject o)
        {
            var bx = o["box"] as JArray;
            if (bx != null)
            {
                if (bx.Count != 6) throw new TaskFail("box=x1,y1,z1,x2,y2,z2");
                int[] b = new int[6];
                for (int i = 0; i < 6; i++) b[i] = (int)bx[i];
                for (int i = 0; i < 3; i++) if (b[i] > b[i + 3]) { int t = b[i]; b[i] = b[i + 3]; b[i + 3] = t; }
                if (b[3] - b[0] > 128 || b[5] - b[2] > 128 || b[4] - b[1] > 40) throw new TaskFail("the box is too big (128 x 40 x 128 at most)");
                return b;
            }
            int r = Math.Max(2, Math.Min(48, (int?)o["r"] ?? 12));
            Vec3d c = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int cx = (int)Math.Floor(c.X), cz = (int)Math.Floor(c.Z);
            int gy = sapi.World.BlockAccessor.GetTerrainMapheightAt(new BlockPos(cx, 0, cz, 0));
            if (o["y"] == null && o["pos"] == null && gy <= 1)
            {
                LoadArea(cx, cz, cx, cz);           // the order comes again by itself (ClaudeBot.cs: «loading it now»)
                throw new TaskFail("the ground at " + cx + " " + cz + " is not loaded; loading it now");
            }
            int y0 = o["y"] != null || o["pos"] != null ? (int)Math.Floor(c.Y) : gy + 1;
            return new[] { cx - r, y0 - 4, cz - r, cx + r, y0 + 12, cz + r };
        }

        static string BoxText(int[] b) => b[0] + "," + b[1] + "," + b[2] + "," + b[3] + "," + b[4] + "," + b[5];
        static bool InBox(int[] b, BlockPos p) => p.X >= b[0] && p.X <= b[3] && p.Y >= b[1] && p.Y <= b[4] && p.Z >= b[2] && p.Z <= b[5];
        static Vec3d BoxMid(int[] b) => new Vec3d((b[0] + b[3]) / 2.0 + 0.5, (b[1] + b[4]) / 2.0, (b[2] + b[5]) / 2.0 + 0.5);

        static double BoxDist(int[] b, Vec3d p)
        {
            double dx = Math.Max(0, Math.Max(b[0] - p.X, p.X - (b[3] + 1))), dz = Math.Max(0, Math.Max(b[2] - p.Z, p.Z - (b[5] + 1)));
            return Math.Sqrt(dx * dx + dz * dz);
        }

        /// <summary>To the orchard first, as a keeper walks into it to look at the trees: farther than 24 m from the box.</summary>
        IEnumerable<object> ToOrchard(int[] b)
        {
            double away = BoxDist(b, bot.ServerPos.XYZ);
            if (away > OrchardWalkMax) throw new TaskFail("the orchard is " + (int)away + " m away (more than " + OrchardWalkMax + "): go there first (goto)");
            if (away > 24)
            {
                // To its middle by the ground there, its column loaded first (GotoGround): the height of a column not
                // loaded is 0 — 19.10 on the live Клод walked for «511805 1 511786», 114 m under the orchard.
                Vec3d mid = BoxMid(b);
                var where = new JObject();
                where["x"] = mid.X;
                where["z"] = mid.Z;
                foreach (object s in GotoGround(where, 6)) yield return s;
            }
            for (int i = 0; i < 40 && LoadArea(b[0], b[2], b[3], b[5]) > 0; i++) yield return 0.25;
        }

        /// <summary>The fruit trees and cuttings in the box, each by its root, with what the keeper sees on them.</summary>
        List<FruitTreeInfo> FruitTrees(int[] b)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var trees = new Dictionary<long, FruitTreeInfo>();
            var order = new List<FruitTreeInfo>();
            var p = new BlockPos(0, 0, 0, 0);
            for (int x = b[0]; x <= b[3]; x++)
                for (int z = b[2]; z <= b[5]; z++)
                    for (int y = b[1]; y <= b[4]; y++)
                    {
                        p.Set(x, y, z);
                        if (!(ba.GetBlock(p) is BlockFruitTreePart)) continue;
                        var be = ba.GetBlockEntity(p) as BlockEntityFruitTreePart;
                        if (be == null) continue;
                        BlockPos root = be.RootOff == null ? p.Copy() : p.AddCopy(be.RootOff.X, be.RootOff.Y, be.RootOff.Z);
                        long k = Key(root);
                        FruitTreeInfo t;
                        if (!trees.TryGetValue(k, out t))
                        {
                            t = new FruitTreeInfo { Root = root };
                            t.RootBe = ba.GetBlockEntity(root) as BlockEntityFruitTreeBranch;
                            t.RootBh = t.RootBe == null ? null : t.RootBe.GetBehavior<FruitTreeRootBH>();
                            trees[k] = t;
                            order.Add(t);
                        }
                        t.Parts++;
                        if (be.PartType == EnumTreePartType.Cutting)
                        {
                            // A cutting: its own root on the soil, or a graft on another tree's stub (then it belongs to that tree).
                            bool own = be.RootOff == null || be.RootOff.IsZero;
                            if (own)
                            {
                                t.Cutting = true;
                                t.DeadCutting = be.FoliageState == EnumFoliageState.Dead;
                                t.CuttingType = be.TreeType;
                                FruitTreeTypeProperties tp = TypePropsOf(FruitBranchBlock(), be.TreeType);
                                t.Chance = tp == null ? 0 : (be.GrowthDir.IsVertical ? tp.CuttingRootingChance : tp.CuttingGraftChance);
                            }
                            else if (be.FoliageState == EnumFoliageState.Dead) t.DeadGrafts++;
                            else t.Grafts++;
                            continue;
                        }
                        if (be.FoliageState == EnumFoliageState.Ripe && be.PartType != EnumTreePartType.Stem)
                        {
                            t.Ripe++;
                            t.RipeAt.Add(p.Copy());
                        }
                        var br = be as BlockEntityFruitTreeBranch;
                        if (br == null || br.FoliageState == EnumFoliageState.Dead) continue;
                        // The trunk (stem and the leader over it, straight up from the root) and its tip: the top branch
                        // with no branch over it — the young trees have no side branch yet, the cutting is taken there.
                        if (br.GrowthDir == BlockFacing.UP && p.X == root.X && p.Z == root.Z)
                        {
                            t.Trunk++;
                            if (br.PartType == EnumTreePartType.Branch && !(ba.GetBlock(p.UpCopy()) is BlockFruitTreeBranch)
                                && (t.Tip == null || p.Y > t.Tip.Y))
                                t.Tip = p.Copy();
                        }
                        // A side branch's end (grown sideways, nothing of the branch beyond it): where a cutting is taken.
                        if (br.PartType == EnumTreePartType.Branch && br.GrowthDir.IsHorizontal
                            && !(ba.GetBlock(p.AddCopy(br.GrowthDir)) is BlockFruitTreeBranch))
                            t.SideEnds.Add(p.Copy());
                        // A stub: a side the branch grew a branch to, with nothing there now (a cutting was taken) — a graft takes there.
                        foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                        {
                            if ((br.SideGrowth & (1 << f.Index)) == 0) continue;
                            BlockPos side = p.AddCopy(f);
                            Block sb = ba.GetBlock(side);
                            if (sb.Id != 0 && !(sb is BlockFruitTreeFoliage) && !sb.IsReplacableBy(FruitBranchBlock())) continue;
                            if (sb is BlockFruitTreeFoliage || sb is BlockFruitTreeBranch) continue;
                            if (ba.GetBlockEntity(side.DownCopy()) is BlockEntityFruitTreeBranch) continue;      // the game would root it, not graft it
                            t.Stubs++;
                            t.StubAt.Add(new KeyValuePair<BlockPos, BlockFacing>(p.Copy(), f));
                        }
                    }
            return order;
        }

        /// <summary>A kind's state as the game's block info says it (days left in it, chill hours when dormant).</summary>
        string KindState(FruitTreeRootBH rb, string kind, FruitTreeProperties pr, double tempNow)
        {
            double now = rb.LastRootTickTotalDays;
            switch (pr.State)
            {
                case EnumFruitTreeState.Young:
                    return "Young(" + N(sapi.World.Calendar.TotalDays - rb.TreePlantedTotalDays) + "d old"
                        + (pr.CycleType == EnumTreeCycleType.Deciduous ? ", rests below " + N(pr.EnterDormancyTemp) + "C" : "") + ")";
                case EnumFruitTreeState.Flowering:
                    return "Flowering(" + N(pr.lastStateChangeTotalDays + pr.FloweringDays - now) + "d)";
                case EnumFruitTreeState.Fruiting:
                    return "Fruiting(ripe in " + N(pr.lastStateChangeTotalDays + pr.FruitingDays - now) + "d)";
                case EnumFruitTreeState.Ripe:
                    return "Ripe(fresh " + N(pr.lastStateChangeTotalDays + pr.RipeDays - now) + "d)";
                case EnumFruitTreeState.Empty:
                    return "Empty(" + (pr.CycleType == EnumTreeCycleType.Deciduous ? "rests below " + N(pr.EnterDormancyTemp) + "C" : "blossoms at year " + N(pr.BlossomAtYearRel)) + ")";
                case EnumFruitTreeState.EnterDormancy:
                    return "EnterDormancy";
                case EnumFruitTreeState.Dormant:
                    return "Dormant(chill " + (int)pr.vernalizedHours + "/" + (int)pr.VernalizationHours + "h at " + N(pr.VernalizationTemp) + "C or below)";
                case EnumFruitTreeState.DormantVernalized:
                    return "DormantVernalized(blossoms at 15C)";
                case EnumFruitTreeState.Dead:
                    return "Dead";
            }
            return pr.State.ToString();
        }

        /// <summary>Cuttings the tree gives by the keeper's rule: side branch ends over the two it keeps, else the leader's
        /// tip of a grown tree (trunk of 5 and more: it keeps 4; past its young days).</summary>
        static int Cuttable(FruitTreeInfo t)
        {
            if (t.Cutting || t.RootBh == null || BearsNow(t)) return 0;
            if (t.SideEnds.Count >= 3) return t.SideEnds.Count - 2;
            return t.Tip != null && t.Trunk >= 5 && !t.RootBh.IsYoung ? 1 : 0;
        }

        /// <summary>Blossoms or fruit on the tree now (a kind flowering or fruiting, or ripe fruit not picked yet): its
        /// branches are left till it is picked. A picked tree stays «Ripe» for its RipeDays, its fruit gone.</summary>
        static bool BearsNow(FruitTreeInfo t)
        {
            if (t.Ripe > 0) return true;
            foreach (var kv in TreeKinds(t.RootBh))
                if (kv.Value.State == EnumFruitTreeState.Flowering || kv.Value.State == EnumFruitTreeState.Fruiting) return true;
            return false;
        }

        string TreeLine(FruitTreeInfo t, double temp)
        {
            if (t.Cutting && (t.RootBh == null || t.Parts <= 1))
                return "cutting " + P(t.Root) + " " + (t.CuttingType ?? "?") + " " + (t.DeadCutting ? "dead" : "establishing " + (int)Math.Round(t.Chance * 100) + "%");
            var sb = new StringBuilder("tree " + P(t.Root) + " ");
            List<KeyValuePair<string, FruitTreeProperties>> kinds = TreeKinds(t.RootBh);
            if (kinds.Count == 0) sb.Append((t.RootBe == null ? "?" : t.RootBe.TreeType) + ":unknown");
            for (int i = 0; i < kinds.Count; i++)
            {
                if (i > 0) sb.Append(' ');
                sb.Append(kinds[i].Key).Append(':').Append(KindState(t.RootBh, kinds[i].Key, kinds[i].Value, temp));
            }
            sb.Append(" parts=").Append(t.Parts).Append(" ripe=").Append(t.Ripe).Append(" ends=").Append(t.SideEnds.Count).Append(" stubs=").Append(t.Stubs)
                .Append(" trunk=").Append(t.Trunk).Append(" cuttable=").Append(Cuttable(t));
            if (t.Grafts > 0) sb.Append(" grafts=").Append(t.Grafts);
            if (t.DeadGrafts > 0) sb.Append(" deadgrafts=").Append(t.DeadGrafts);
            if (t.RootBh != null && t.RootBh.IsYoung) sb.Append(" young");
            return sb.ToString();
        }

        /// <summary>orchard look: the trees and cuttings in the box, each with its state, and the season there.</summary>
        IEnumerable<object> OrchardLook(JObject o)
        {
            int[] b = OrchardBox(o);
            foreach (object s in ToOrchard(b)) yield return s;
            List<FruitTreeInfo> trees = FruitTrees(b);
            var mid = BoxMid(b).AsBlockPos;
            ClimateCondition cc = sapi.World.BlockAccessor.GetClimateAt(mid, EnumGetClimateMode.NowValues);
            double temp = cc == null ? double.NaN : cc.Temperature;
            int nTrees = 0, nCut = 0, nDeadCut = 0, ripeTrees = 0, ripeParts = 0, stubs = 0, ends = 0, cuttable = 0;
            var kinds = new Dictionary<string, int>();
            var lines = new List<string>();
            foreach (FruitTreeInfo t in trees)
            {
                lines.Add(TreeLine(t, temp));
                if (t.Cutting && (t.RootBh == null || t.Parts <= 1))
                {
                    nCut++;
                    if (t.DeadCutting) nDeadCut++;
                    continue;
                }
                nTrees++;
                foreach (var kv in TreeKinds(t.RootBh)) Count(kinds, kv.Key, 1);
                if (t.Ripe > 0) ripeTrees++;
                ripeParts += t.Ripe;
                stubs += t.Stubs;
                ends += t.SideEnds.Count;
                cuttable += Cuttable(t);
            }
            var head = new StringBuilder("orchard " + BoxText(b) + ": " + nTrees + " trees");
            if (kinds.Count > 0) head.Append(" (").Append(Summary(kinds)).Append(")");
            head.Append(", ").Append(nCut).Append(" cuttings (").Append(nDeadCut).Append(" dead); ripe ").Append(ripeTrees)
                .Append(" trees, ").Append(ripeParts).Append(" parts with fruit; side ends ").Append(ends).Append(", stubs ").Append(stubs)
                .Append(", cuttable ").Append(cuttable);
            head.Append("; ").Append(sapi.World.Calendar.GetSeason(mid).ToString().ToLowerInvariant()).Append(' ')
                .Append(double.IsNaN(temp) ? "?" : N(temp)).Append("C");
            lines.Insert(0, head.ToString());
            if ((bool?)o["parts"] == true)
            {
                // Every block of the trees, for the one who studies them (an engineer, a curious keeper).
                IBlockAccessor ba = sapi.World.BlockAccessor;
                var q = new BlockPos(0, 0, 0, 0);
                for (int x = b[0]; x <= b[3]; x++)
                    for (int z = b[2]; z <= b[5]; z++)
                        for (int y = b[1]; y <= b[4]; y++)
                        {
                            q.Set(x, y, z);
                            var pb = ba.GetBlockEntity(q) as BlockEntityFruitTreePart;
                            if (pb == null) continue;
                            var br = pb as BlockEntityFruitTreeBranch;
                            lines.Add("  " + P(q) + " " + ba.GetBlock(q).Code.Path + " " + pb.PartType + " " + pb.GrowthDir.Code + " "
                                + pb.FoliageState + " h" + pb.Height + (pb.RootOff == null ? "" : " root" + pb.RootOff)
                                + (br == null ? "" : " side" + br.SideGrowth));
                        }
            }
            job.Status = string.Join("\n", lines.ToArray());
        }

        /// <summary>Cells to stand on from which the eye sees the block within reach, the ground under a tall crown
        /// included (UseSpots looks 3 blocks down only: the top of an apple tree is 5–6 blocks over its root).</summary>
        List<UseSpot> FruitSpots(BlockPos pos, List<Vec3d> aims)
        {
            var spots = new List<UseSpot>();
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d me = bot.ServerPos.XYZ;
            for (int x = pos.X - 3; x <= pos.X + 3; x++)
                for (int z = pos.Z - 3; z <= pos.Z + 3; z++)
                    for (int y = pos.Y - 6; y <= pos.Y + 1; y++)
                    {
                        if (x == pos.X && z == pos.Z) continue;
                        var c = new BlockPos(x, y, z, 0);
                        double feet;
                        if (!StandIn(c, out feet) || !Free(c.UpCopy())) continue;
                        if (ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0) continue;
                        if (ba.GetBlock(c.DownCopy()) is BlockFruitTreePart) continue;          // not up in the crown
                        var at = new Vec3d(x + 0.5, feet, z + 0.5);
                        if (SeenPoint(EyeAt(at), pos, aims) == null) continue;
                        spots.Add(new UseSpot { Cell = c, Feet = at, Score = me.DistanceTo(at) + Math.Abs(feet - pos.Y) * 0.3 });
                    }
            spots.Sort((a1, a2) => a1.Score.CompareTo(a2.Score));
            return spots;
        }

        /// <summary>Within reach and sight of a block of the crown, from the ground round the tree.</summary>
        IEnumerable<object> ReachCrown(BlockPos pos)
        {
            List<Vec3d> aims = AimPointsOf(pos);
            if (SeenPoint(EyeAt(bot.ServerPos.XYZ), pos, aims) != null) yield break;
            List<UseSpot> spots = FruitSpots(pos, aims);
            if (spots.Count == 0) throw new TaskFail("high up: no place on the ground to reach " + P(pos) + " from");
            string why = null;
            int tries = 0;
            foreach (UseSpot s in spots)
            {
                if (++tries > 3) break;
                IEnumerator<object> walk = WalkTo(s.Feet, 0.45).GetEnumerator();
                bool walked = true;
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        why = f.Message;
                        walked = false;
                        break;
                    }
                    yield return walk.Current;
                }
                if (!walked) continue;
                var ok = new bool[1];
                foreach (object st in StepTo(s.Feet, 0.12, 3, ok)) yield return st;
                if (SeenPoint(EyeAt(bot.ServerPos.XYZ), pos, aims) != null) yield break;
                why = "from " + P(bot.ServerPos.XYZ) + " the line meets " + WhatHides(EyeAt(bot.ServerPos.XYZ), pos);
            }
            throw new TaskFail("could not get within reach of " + P(pos) + (why != null ? " (" + why + ")" : ""));
        }

        /// <summary>The fruit a kind of tree gives (fruit-redapple for redapple), by its FruitStacks.</summary>
        string FruitCodeOf(string kind)
        {
            BlockDropItemStack[] fs = FruitStacks(FruitBranchBlock(), kind);
            if (fs == null) return null;
            foreach (BlockDropItemStack d in fs)
                if (d != null && d.ResolvedItemstack != null) return d.ResolvedItemstack.Collectible.Code.Path;
            return null;
        }

        /// <summary>Room in the bag for a fruit of this kind: an empty slot, or a stack of it not full.</summary>
        bool RoomFor(string code)
        {
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty) return true;
                ItemStack st = bag[i].Itemstack;
                if (st.Collectible.Code.Path == code && st.StackSize < st.Collectible.MaxStackSize) return true;
            }
            return false;
        }

        /// <summary>orchard pick [box=|x z r] [n=200]: every ripe block of the trees there within reach from the ground,
        /// nearest first, each held 1.2 s as a player holds the button; the fruit into the bag.</summary>
        IEnumerable<object> OrchardPick(JObject o)
        {
            int[] b = OrchardBox(o);
            int n = Math.Max(1, Math.Min(400, (int?)o["n"] ?? 200));
            foreach (object s in ToOrchard(b)) yield return s;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var todo = new List<BlockPos>();
            foreach (FruitTreeInfo t in FruitTrees(b)) todo.AddRange(t.RipeAt);
            if (todo.Count == 0) throw new TaskFail("no ripe fruit on the trees in " + BoxText(b));
            Dictionary<string, int> had = CarriedCounts();
            var got = new Dictionary<string, int>();
            int picked = 0, high = 0, missed = 0;
            string stop = null;
            var skip = new HashSet<long>();
            while (picked < n)
            {
                Vec3d me = bot.ServerPos.XYZ;
                BlockPos at = null;
                double best = double.MaxValue;
                foreach (BlockPos p in todo)
                {
                    if (skip.Contains(Key(p))) continue;
                    double d = me.SquareDistanceTo(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
                    if (d < best) { best = d; at = p; }
                }
                if (at == null) break;
                skip.Add(Key(at));
                if (!RipeFruit(at)) continue;                       // someone was quicker
                var be = ba.GetBlockEntity(at) as BlockEntityFruitTreePart;
                string fruitCode = be == null ? null : FruitCodeOf(be.TreeType);
                if (fruitCode != null && !RoomFor(fruitCode)) { stop = "my bag is full"; break; }
                string fail = null;
                IEnumerator<object> reach = ReachCrown(at).GetEnumerator();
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
                    if (fail.StartsWith("high up")) high++;
                    else missed++;
                    if (missed >= 6) { stop = "could not get to the trees: " + fail; break; }
                    continue;
                }
                if (!RipeFruit(at)) continue;
                FaceTowards(MidOf(at));
                sapi.World.PlaySoundAt(PlantSound, at.X + 0.5, at.Y + 0.5, at.Z + 0.5, null, true, 16);
                PlayAnim("interactstatic");
                yield return 1.2;                                   // held as the game wants it: more than 1.1 s
                StopAnim("interactstatic");
                if (!RipeFruit(at)) continue;
                HarvestFruit(at);
                picked++;
                if (picked % 8 == 0)
                {
                    CountNew(had, got);
                    Progress("picked " + picked + " of " + todo.Count + ": " + Summary(got));
                    had = CarriedCounts();
                }
                yield return 0.15;
            }
            CountNew(had, got);
            // What fell beside the bot (a full bag spills the rest at its feet) is gathered while there is room.
            foreach (EntityItem ei in GroundItems(bot.ServerPos.XYZ, 3, st => st.Collectible.Code.Path.StartsWith("fruit-")))
            {
                if (!ei.Alive) continue;
                bool full = false;
                IEnumerator<object> pick = PickUp(ei).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!pick.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        full = true;
                        break;
                    }
                    yield return pick.Current;
                }
                if (full) break;
            }
            if (picked == 0)
                throw new TaskFail("picked nothing: " + (stop ?? (high > 0 ? high + " ripe parts are too high to reach from the ground" : "could not reach the ripe parts")));
            int left = 0;
            foreach (BlockPos p in todo) if (RipeFruit(p)) left++;
            job.Status = "picked " + Summary(got) + " from " + picked + " ripe parts"
                + (left > 0 ? "; " + left + " left on the trees" + (high > 0 ? " (" + high + " too high)" : "") : "")
                + (stop != null ? "; stopped: " + stop : "") + "; " + CarriedText();
        }

        static bool IsCutting(ItemStack st) => st != null && st.Collectible.Code != null && st.Collectible.Code.Path == "fruittree-cutting";

        System.Func<ItemStack, bool> CuttingMatch(string kind) =>
            st => IsCutting(st) && (string.IsNullOrEmpty(kind) || kind == "any" || (st.Attributes != null && st.Attributes.GetString("type", "") == kind));

        static string CuttingKind(ItemStack st) => st == null || st.Attributes == null ? "?" : st.Attributes.GetString("type", "?");

        /// <summary>orchard cut [box=|x z r|pos=<branch>] [type=] [n=1]: cuttings off the ends of side branches with an
        /// axe or a knife (tier 1), as a gardener takes them; a tree keeps at least two of its side branches.</summary>
        IEnumerable<object> OrchardCut(JObject o)
        {
            int[] b = OrchardBox(o);
            int n = Math.Max(1, Math.Min(16, (int?)o["n"] ?? 1));
            string kind = (string)o["type"];
            foreach (object s in ToOrchard(b)) yield return s;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var cand = new List<BlockPos>();
            BlockPos only = null;
            if (o["pos"] is JArray)
            {
                Vec3d v = TargetOf(o);
                only = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
            }
            foreach (FruitTreeInfo t in FruitTrees(b))
            {
                if (t.Cutting || t.RootBh == null) continue;
                bool dead = false, ripeNow = BearsNow(t);
                foreach (var kv in TreeKinds(t.RootBh))
                    if (kv.Value.State == EnumFruitTreeState.Dead) dead = true;
                if (dead) continue;
                var ends = new List<BlockPos>(t.SideEnds);
                if (only == null)
                {
                    if (ripeNow && o["anytime"] == null) continue;       // not the branches with fruit on them
                    // A tree keeps two side branches at least; with none to spare, the leader's tip of a grown tree (a trunk
                    // of 5 and more, it keeps 4; past its young days) — it grows a new top.
                    if (t.SideEnds.Count >= 3) for (int i = 0; i < ends.Count - 2; i++) cand.Add(ends[i]);
                    else if (t.Tip != null && t.Trunk >= 5 && !t.RootBh.IsYoung) cand.Add(t.Tip);
                }
                else
                {
                    foreach (BlockPos e in ends) if (e.Equals(only)) cand.Add(e);
                    if (t.Tip != null && t.Tip.Equals(only)) cand.Add(t.Tip);
                }
            }
            cand.RemoveAll(p =>
            {
                var be = ba.GetBlockEntity(p) as BlockEntityFruitTreePart;
                return be == null || (!string.IsNullOrEmpty(kind) && kind != "any" && be.TreeType != kind);
            });
            if (cand.Count == 0)
                throw new TaskFail(only != null ? "no side branch end of a fruit tree at " + P(only)
                    : "no side branch to take a cutting from in " + BoxText(b) + (string.IsNullOrEmpty(kind) ? "" : " (" + kind + ")")
                      + ": a tree keeps two side branches, a young one (or a trunk under 5 blocks) its leader, and those with fruit are left till it is picked");
            Dictionary<string, int> had = CarriedCounts();
            var got = new Dictionary<string, int>();
            int cut = 0;
            string why = null;
            var tried = new HashSet<long>();
            while (cut < n)
            {
                Vec3d me = bot.ServerPos.XYZ;
                BlockPos at = null;
                double best = double.MaxValue;
                foreach (BlockPos p in cand)
                {
                    if (tried.Contains(Key(p))) continue;
                    double d = me.SquareDistanceTo(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
                    if (d < best) { best = d; at = p; }
                }
                if (at == null) break;
                tried.Add(Key(at));
                if (!(ba.GetBlock(at) is BlockFruitTreeBranch)) continue;
                var mid = MidOf(at);
                var before = new HashSet<long>();
                foreach (EntityItem ei in GroundItems(mid, 4, st => true)) before.Add(ei.EntityId);
                var outcome = new string[2];
                foreach (object s in CutBranch(at, outcome)) yield return s;
                if (outcome[1] != null) { why = outcome[1]; break; }
                if (outcome[0] != null) { why = outcome[0]; continue; }
                cut++;
                yield return 0.5;
                foreach (EntityItem ei in GroundItems(mid, 5, st => IsCutting(st) || st.Collectible.Code.Path.StartsWith("fruit-")))
                {
                    if (before.Contains(ei.EntityId) || !ei.Alive) continue;
                    bool full = false;
                    IEnumerator<object> pick = PickUp(ei).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!pick.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            why = f.Message;
                            full = true;
                            break;
                        }
                        yield return pick.Current;
                    }
                    if (full) break;
                }
            }
            CountNew(had, got);
            int cuttings = 0;
            var kinds = new Dictionary<string, int>();
            for (int i = 0; i < bag.Count; i++)
                if (!bag[i].Empty && IsCutting(bag[i].Itemstack)) { cuttings += bag[i].StackSize; Count(kinds, CuttingKind(bag[i].Itemstack), bag[i].StackSize); }
            if (cut == 0) throw new TaskFail("took no cutting: " + (why ?? "could not get to the side branches"));
            job.Status = "cut " + cut + " branch" + (cut == 1 ? "" : "es") + "; got " + (got.Count == 0 ? "nothing" : Summary(got))
                + "; cuttings in my bag: " + cuttings + (kinds.Count > 0 ? " (" + Summary(kinds) + ")" : "") + (why != null ? "; stopped: " + why : "");
        }

        /// <summary>
        /// One branch cut off with an axe, as a player takes a cutting: the branch needs a tool of tier 1
        /// (requiredMiningTier; a knife or shears have none and cannot cut it). The game's axe on a side branch breaks
        /// that block only (GetTreeFellingBehavior: NoChop); on the leader's tip it fells the tip with the crown over it
        /// — the same blocks as the tip broken here, its loose leaves following (BlockEntityFruitTreeBranch.OnBlockBroken).
        /// Never the stem or the trunk lower down: that fells the tree. outcome[0]: why this one was left; outcome[1]:
        /// why the cutting must stop.
        /// </summary>
        IEnumerable<object> CutBranch(BlockPos at, string[] outcome)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block block = ba.GetBlock(at);
            var be = ba.GetBlockEntity(at) as BlockEntityFruitTreeBranch;
            if (!(block is BlockFruitTreeBranch) || be == null) { outcome[0] = "no branch at " + P(at) + " any more"; yield break; }
            int tierNeed = Math.Max(1, block.RequiredMiningTier);
            System.Func<ItemStack, bool> blade = st => st != null && st.Collectible.ToolTier >= tierNeed && st.Collectible.Tool == EnumTool.Axe;
            if (bot.RightHandItemSlot.Empty || !blade(bot.RightHandItemSlot.Itemstack))
            {
                if (!Equip(blade))
                {
                    IEnumerator<object> spare = Fetch("axe").GetEnumerator();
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
                    if (bot.RightHandItemSlot.Empty || !blade(bot.RightHandItemSlot.Itemstack)) Equip(blade);
                }
            }
            ItemSlot hand = bot.RightHandItemSlot;
            if (hand.Empty || !blade(hand.Itemstack))
            {
                outcome[1] = "I need an axe (stone or better: a branch takes tier " + tierNeed + ", a knife cannot cut it) to take a cutting - " + CarriedText();
                yield break;
            }
            string fail = null;
            IEnumerator<object> reach = ReachCrown(at).GetEnumerator();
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
            if (fail != null) { outcome[0] = fail; yield break; }
            hand = bot.RightHandItemSlot;
            if (hand.Empty || !blade(hand.Itemstack)) { outcome[1] = "my axe is gone"; yield break; }
            var aim = MidOf(at);
            var sel = new BlockSelection { Position = at.Copy(), Face = FaceTowardsBot(at, bot.ServerPos.XYZ), HitPosition = new Vec3d(0.5, 0.5, 0.5) };
            float resistance = block.GetResistance(ba, at);
            float total = Math.Min(12f, resistance / Math.Max(0.1f, MiningSpeedOf(hand, sel, block)));
            double until = Seconds + total, nextHit = 0, nextCrack = 0;
            try
            {
                bot.ServerControls.LeftMouseDown = true;
                while (Seconds < until)
                {
                    FaceTowards(aim);
                    if (Seconds >= nextHit)
                    {
                        nextHit = Seconds + 0.5;
                        sapi.World.PlaySoundAt(ChopSound, aim.X, aim.Y, aim.Z, null, true, 24, 0.6f);
                        sapi.World.SpawnCubeParticles(at, aim, 0.3f, 4, 0.5f);
                    }
                    if (Seconds >= nextCrack)
                    {
                        nextCrack = Seconds + 0.4;
                        ba.DamageBlock(at, sel.Face, (float)(resistance * 0.4 / Math.Max(0.1, total)));
                    }
                    yield return 0.1;
                }
            }
            finally
            {
                if (bot != null) bot.ServerControls.LeftMouseDown = false;
            }
            if (ba.GetBlock(at).Id != block.Id) { outcome[0] = "someone else cut it first"; yield break; }
            block.OnBlockBroken(sapi.World, at, null);          // the game: its cutting, the leaves it held, their fruit
            hand = bot.RightHandItemSlot;
            if (!hand.Empty)
            {
                string had = CodeOf(hand);
                hand.Itemstack.Collectible.DamageItem(sapi.World, bot, hand);
                hand.MarkDirty();
                SyncGear();
                if (hand.Empty) Progress("my " + had + " broke");
            }
        }

        /// <summary>Soil (not a garden bed) under the cell, the cell free, room for the crown above (6 blocks), no fire near,
        /// the bot may work there.</summary>
        string BadForCutting(BlockPos cell, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block soil = ba.GetBlock(cell.DownCopy(), BlockLayersAccess.Solid);
            if (soil.Fertility <= 0) return "no soil under it";
            if (soil.Code != null && soil.Code.Path.StartsWith("farmland")) return "a garden bed";
            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
            Block cutting = FruitBranchBlock();
            if (at.Id != 0 && !IsClearablePlant(at) && !at.IsReplacableBy(cutting)) return "taken by " + at.Code.ToShortString();
            if (ba.GetBlock(cell, BlockLayersAccess.Fluid).Id != 0) return "water";
            var up = cell.Copy();
            for (int i = 1; i <= 6; i++)
            {
                up.Y = cell.Y + i;
                Block u = ba.GetBlock(up, BlockLayersAccess.Solid);
                if (u.Id != 0 && !u.IsReplacableBy(cutting) && !(u is BlockLeaves)) return "no room for the crown (" + u.Code.ToShortString() + " above)";
            }
            if (NearFire(cell) != null) return "a fire near";
            return WorkBlocked(cell, forPlayer);
        }

        /// <summary>No fruit tree, cutting or tree trunk closer than gap along x and z (the crowns grow 2–3 blocks round).</summary>
        bool RoomForFruitTree(BlockPos cell, int gap, List<BlockPos> planted)
        {
            foreach (BlockPos p in planted) if (Math.Max(Math.Abs(p.X - cell.X), Math.Abs(p.Z - cell.Z)) < gap) return false;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var q = new BlockPos(0, 0, 0, 0);
            for (int dx = 1 - gap; dx < gap; dx++)
                for (int dz = 1 - gap; dz < gap; dz++)
                    for (int dy = -2; dy <= 2; dy++)
                    {
                        q.Set(cell.X + dx, cell.Y + dy, cell.Z + dz);
                        Block bl = ba.GetBlock(q, BlockLayersAccess.Solid);
                        if (bl is BlockFruitTreeBranch || (bl.Id != 0 && (IsTreeWood(bl) || (bl.Code != null && bl.Code.Path.StartsWith("sapling"))))) return false;
                    }
            return true;
        }

        /// <summary>Sets a cutting from the bag into the cell (on soil, or on a stub when graft is the branch's face);
        /// null when it stands, else why not.</summary>
        string SetCutting(BlockPos cell, System.Func<ItemStack, bool> match, BlockFacing graftFace)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int bi = BagFind(match);
            if (bi < 0) return "no cuttings left";
            ItemStack st = bag[bi].Itemstack;
            Block block = st.Block;
            if (block == null) return "not a cutting";
            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
            if (at.Id != 0 && IsClearablePlant(at)) ba.BreakBlock(cell, null);
            var sel = new BlockSelection
            {
                Position = cell.Copy(),
                Face = graftFace ?? BlockFacing.UP,
                HitPosition = new Vec3d(0.5, graftFace == null ? 0 : 0.5, 0.5),
                DidOffset = graftFace != null
            };
            ItemStack one = st.Clone();
            one.StackSize = 1;
            string fail = "";
            if (!block.TryPlaceBlock(sapi.World, null, one, sel, ref fail))
                return fail == "fruittreecutting-ctypemix" ? "a deciduous tree takes no evergreen graft (and back)"
                    : fail == "fruittreecutting" ? "a cutting is set on soil or on a stub of a branch" : "it does not take here (" + fail + ")";
            var be = ba.GetBlockEntity(cell) as BlockEntityFruitTreePart;
            if (be == null || be.PartType != EnumTreePartType.Cutting)
                return "set, but the game made no cutting of it";
            sapi.World.PlaySoundAt(DirtSound, cell.X + 0.5, cell.Y, cell.Z + 0.5, null);
            bag[bi].TakeOut(1);
            bag[bi].MarkDirty();
            SaveBag();
            return null;
        }

        /// <summary>orchard plant [type=] [cells=[[x,z],…] | box=|x z r] [gap=5] [n=]: cuttings from the bag on soil, gap
        /// blocks apart (the crowns grow wide), nearest hole first.</summary>
        IEnumerable<object> OrchardPlant(JObject o)
        {
            string kind = (string)o["type"];
            System.Func<ItemStack, bool> match = CuttingMatch(kind);
            if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) Unequip();
            if (BagFind(match) < 0) throw new TaskFail("I have no fruit tree cuttings" + (string.IsNullOrEmpty(kind) ? "" : " of " + kind) + " to plant (" + CarriedText() + ")");
            int gap = Math.Max(2, Math.Min(10, (int?)o["gap"] ?? 5));
            int n = Math.Max(1, Math.Min(64, (int?)o["n"] ?? 64));
            string forPlayer = ForPlayer(o);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var holes = new List<BlockPos>();
            var points = o["cells"] as JArray;
            int[] b = null;
            if (points != null)
            {
                foreach (JToken t in points)
                {
                    var c = t as JArray;
                    if (c == null || c.Count < 2) throw new TaskFail("cells=[[x,z],...] or [[x,y,z],...]");
                    int x = (int)c[0], z = (int)c[c.Count - 1];
                    for (int i = 0; i < 20 && LoadArea(x, z, x, z) > 0; i++) yield return 0.25;
                    int gy = c.Count == 3 ? (int)c[1] - 1 : ba.GetTerrainMapheightAt(new BlockPos(x, 0, z, 0));
                    holes.Add(new BlockPos(x, gy + 1, z, 0));
                }
            }
            else
            {
                b = OrchardBox(o);
                foreach (object s in ToOrchard(b)) yield return s;
                // Rows gap apart, as an orchard is laid out (ox, oz: the rows' offset, x mod gap - the trees already
                // standing set it), from the box's corner by default; the free ones in turn.
                int ox = o["ox"] != null ? (((int)o["ox"] % gap) + gap) % gap : ((b[0] + gap / 2) % gap + gap) % gap;
                int oz = o["oz"] != null ? (((int)o["oz"] % gap) + gap) % gap : ((b[2] + gap / 2) % gap + gap) % gap;
                int sx = b[0] + (((ox - b[0]) % gap) + gap) % gap, sz = b[2] + (((oz - b[2]) % gap) + gap) % gap;
                for (int x = sx; x <= b[3]; x += gap)
                    for (int z = sz; z <= b[5]; z += gap)
                    {
                        int gy;
                        char k = Classify(x, z, out gy);
                        if (gy <= 0 || k == 'T' || k == '~' || k == 'L' || gy + 1 < b[1] || gy + 1 > b[4]) continue;
                        holes.Add(new BlockPos(x, gy + 1, z, 0));
                    }
            }
            var planted = new List<BlockPos>();
            var kinds = new Dictionary<string, int>();
            string why = null;
            int bad = 0;
            while (planted.Count < n && BagFind(match) >= 0)
            {
                Vec3d me = bot.ServerPos.XYZ;
                holes.Sort((h1, h2) => (Sq(h1.X + 0.5 - me.X) + Sq(h1.Z + 0.5 - me.Z)).CompareTo(Sq(h2.X + 0.5 - me.X) + Sq(h2.Z + 0.5 - me.Z)));
                BlockPos hole = null;
                for (int i = 0; i < holes.Count; i++)
                {
                    BlockPos c = holes[i];
                    holes.RemoveAt(i);
                    i--;
                    if (Occupied(c)) continue;
                    string no = BadForCutting(c, forPlayer);
                    if (no == null && !RoomForFruitTree(c, gap, planted)) no = "another tree within " + (gap - 1) + " blocks";
                    if (no != null) { why = P(c) + ": " + no; bad++; continue; }
                    hole = c;
                    break;
                }
                if (hole == null) break;
                string fail = null;
                IEnumerator<object> walk = ReachFor(hole).GetEnumerator();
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
                if (fail != null) { why = P(hole) + ": " + fail; continue; }
                FaceTowards(new Vec3d(hole.X + 0.5, hole.Y, hole.Z + 0.5));
                bot.ServerControls.Sneak = true;
                PlayAnim("interactstatic");
                yield return 0.6;
                StopAnim("interactstatic");
                int bi = BagFind(match);
                string k2 = bi < 0 ? "?" : CuttingKind(bag[bi].Itemstack);
                string no2 = SetCutting(hole, match, null);
                bot.ServerControls.Sneak = false;
                if (no2 != null) { why = P(hole) + ": " + no2; continue; }
                planted.Add(hole);
                Count(kinds, k2, 1);
                if (planted.Count % 4 == 0) Progress("planted " + planted.Count + " cuttings (" + Summary(kinds) + ")");
                yield return 0.3;
            }
            if (planted.Count == 0) throw new TaskFail("planted no cutting: " + (why ?? "no free soil with room for a tree there (gap " + gap + ")"));
            var list = new StringBuilder();
            foreach (BlockPos p in planted) list.Append(list.Length > 0 ? ";" : "").Append(P(p));
            job.Status = "planted " + planted.Count + " cuttings (" + Summary(kinds) + ") at " + list
                + "; they take root at the first warm growth step (12C and more), some die" + (BagFind(match) >= 0 ? "; cuttings left in my bag" : "")
                + (holes.Count == 0 && planted.Count < n && BagFind(match) >= 0 ? "; no more room here" : "");
        }

        /// <summary>orchard graft [pos=<branch> side=n|e|s|w | box=…] [type=] [n=1]: a cutting set on the stub a removed
        /// side branch left — the tree then bears that kind on the new branch too.</summary>
        IEnumerable<object> OrchardGraft(JObject o)
        {
            string kind = (string)o["type"];
            System.Func<ItemStack, bool> match = CuttingMatch(kind);
            if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) Unequip();
            if (BagFind(match) < 0) throw new TaskFail("I have no fruit tree cuttings" + (string.IsNullOrEmpty(kind) ? "" : " of " + kind) + " to graft (" + CarriedText() + ")");
            int n = Math.Max(1, Math.Min(16, (int?)o["n"] ?? 1));
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var stubs = new List<KeyValuePair<BlockPos, BlockFacing>>();
            string side = ((string)o["side"] ?? "").ToLowerInvariant();
            if (o["pos"] is JArray && side.Length > 0)
            {
                Vec3d v = TargetOf(o);
                var bp = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
                BlockFacing f = BlockFacing.FromFirstLetter(side[0]);
                if (f == null || !f.IsHorizontal) throw new TaskFail("side=n|e|s|w");
                stubs.Add(new KeyValuePair<BlockPos, BlockFacing>(bp, f));
            }
            else
            {
                int[] b = OrchardBox(o);
                foreach (object s in ToOrchard(b)) yield return s;
                foreach (FruitTreeInfo t in FruitTrees(b)) stubs.AddRange(t.StubAt);
                if (stubs.Count == 0) throw new TaskFail("no stub to graft on in " + BoxText(b) + ": take a cutting off a side branch first (orchard cut), its stub takes a graft");
            }
            int done = 0;
            string why = null;
            var kinds = new Dictionary<string, int>();
            foreach (var st in stubs)
            {
                if (done >= n || BagFind(match) < 0) break;
                var br = ba.GetBlockEntity(st.Key) as BlockEntityFruitTreeBranch;
                if (br == null) { why = "no fruit tree branch at " + P(st.Key); continue; }
                if ((br.SideGrowth & (1 << st.Value.Index)) == 0) { why = "the branch at " + P(st.Key) + " never grew to the " + st.Value.Code; continue; }
                BlockPos cell = st.Key.AddCopy(st.Value);
                string fail = null;
                IEnumerator<object> walk = ReachCrown(st.Key).GetEnumerator();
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
                if (fail != null) { why = fail; continue; }
                FaceTowards(MidOf(cell));
                PlayAnim("interactstatic");
                yield return 0.8;
                StopAnim("interactstatic");
                int bi = BagFind(match);
                string k2 = bi < 0 ? "?" : CuttingKind(bag[bi].Itemstack);
                string no = SetCutting(cell, match, st.Value);
                if (no != null) { why = P(cell) + ": " + no; continue; }
                done++;
                Count(kinds, k2, 1);
            }
            if (done == 0) throw new TaskFail("grafted nothing: " + (why ?? "no stub within reach"));
            job.Status = "grafted " + done + " cutting" + (done == 1 ? "" : "s") + " (" + Summary(kinds) + "); a graft takes at the first warm growth step (60%)";
        }

        /// <summary>orchard clear [box=|x z r]: the dead cuttings dug out (2 firewood each), their places free again.</summary>
        IEnumerable<object> OrchardClear(JObject o)
        {
            int[] b = OrchardBox(o);
            foreach (object s in ToOrchard(b)) yield return s;
            var dead = new List<BlockPos>();
            foreach (FruitTreeInfo t in FruitTrees(b)) if (t.Cutting && t.DeadCutting && t.Parts <= 1) dead.Add(t.Root);
            if (dead.Count == 0) throw new TaskFail("no dead cuttings in " + BoxText(b));
            Dictionary<string, int> had = CarriedCounts();
            var got = new Dictionary<string, int>();
            int cleared = 0;
            string why = null;
            foreach (BlockPos at in dead)
            {
                var mid = MidOf(at);
                var before = new HashSet<long>();
                foreach (EntityItem ei in GroundItems(mid, 3, st => true)) before.Add(ei.EntityId);
                var outcome = new string[2];
                foreach (object s in DigBlock(at, outcome)) yield return s;
                if (outcome[1] != null) { why = outcome[1]; break; }
                if (outcome[0] != null) { why = outcome[0]; continue; }
                cleared++;
                yield return 0.4;
                foreach (EntityItem ei in GroundItems(mid, 3, st => true))
                {
                    if (before.Contains(ei.EntityId) || !ei.Alive) continue;
                    bool full = false;
                    IEnumerator<object> pick = PickUp(ei).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!pick.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            full = true;
                            break;
                        }
                        yield return pick.Current;
                    }
                    if (full) break;
                }
            }
            CountNew(had, got);
            if (cleared == 0) throw new TaskFail("cleared no dead cutting: " + (why ?? "could not get to them"));
            job.Status = "cleared " + cleared + " dead cutting" + (cleared == 1 ? "" : "s") + "; got " + (got.Count == 0 ? "nothing" : Summary(got))
                + (why != null ? "; stopped: " + why : "");
        }

        /// <summary>orchard site [x= z=] [w=13] [d=13] [rmin=12] [rmax=96] [avoid=[[x1,z1,x2,z2],…]]: a place for a new orchard
        /// near the point — soil, nearly level (2 blocks at most), open, no water, trees, buildings or beds, clear of the
        /// areas named; the nearest such box, as x1,y1,z1,x2,y2,z2.</summary>
        IEnumerable<object> OrchardSite(JObject o)
        {
            Vec3d c = o["x"] != null || o["pos"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int w = Math.Max(5, Math.Min(40, (int?)o["w"] ?? 13)), d = Math.Max(5, Math.Min(40, (int?)o["d"] ?? 13));
            int rmin = Math.Max(0, Math.Min(200, (int?)o["rmin"] ?? 12)), rmax = Math.Max(rmin + 4, Math.Min(256, (int?)o["rmax"] ?? 96));
            int cx = (int)Math.Floor(c.X), cz = (int)Math.Floor(c.Z);
            var avoid = new List<int[]>();
            var av = o["avoid"] as JArray;
            if (av != null)
                foreach (JToken t in av)
                {
                    var a = t as JArray;
                    if (a != null && a.Count == 4) avoid.Add(new[] { Math.Min((int)a[0], (int)a[2]), Math.Min((int)a[1], (int)a[3]), Math.Max((int)a[0], (int)a[2]), Math.Max((int)a[1], (int)a[3]) });
                }
            for (int i = 0; i < 60 && LoadArea(cx - rmax - w, cz - rmax - d, cx + rmax + w, cz + rmax + d) > 0; i++) yield return 0.25;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var heights = new Dictionary<long, int>();
            var kinds = new Dictionary<long, char>();
            System.Func<int, int, int> ground = (x, z) =>
            {
                long k = ((long)x << 32) ^ (uint)z;
                int gy;
                if (heights.TryGetValue(k, out gy)) return gy;
                char ch = Classify(x, z, out gy);
                heights[k] = gy;
                kinds[k] = ch;
                return gy;
            };
            System.Func<int, int, char> kindAt = (x, z) => { ground(x, z); return kinds[((long)x << 32) ^ (uint)z]; };
            string lastWhy = null;
            int looked = 0;
            for (int r = rmin; r <= rmax; r += 4)
            {
                // The ring's candidate corners, nearest first along it.
                var ring = new List<int[]>();
                for (int a = 0; a < 360; a += Math.Max(6, 360 / Math.Max(8, r)))
                {
                    double rad = a * Math.PI / 180;
                    int x0 = cx + (int)Math.Round(r * Math.Cos(rad)) - w / 2, z0 = cz + (int)Math.Round(r * Math.Sin(rad)) - d / 2;
                    ring.Add(new[] { x0, z0 });
                }
                foreach (int[] s in ring)
                {
                    int x0 = s[0], z0 = s[1], x1 = x0 + w - 1, z1 = z0 + d - 1;
                    bool clash = false;
                    foreach (int[] a in avoid) if (x0 <= a[2] + 2 && a[0] - 2 <= x1 && z0 <= a[3] + 2 && a[1] - 2 <= z1) clash = true;
                    if (clash) continue;
                    looked++;
                    int lo = int.MaxValue, hi = int.MinValue, soil = 0, cells = 0;
                    string why = null;
                    for (int x = x0; x <= x1 && why == null; x++)
                        for (int z = z0; z <= z1 && why == null; z++)
                        {
                            int gy = ground(x, z);
                            char k = kindAt(x, z);
                            cells++;
                            if (gy <= 0 || k == '?') why = "unknown ground";
                            else if (k == '~' || k == 'L' || k == '_') why = "water";
                            else if (k == 'T') why = "trees";
                            else if (k == 'B' || k == 'C' || k == 'A' || k == 'H' || k == 'F') why = "built";
                            else if (k == 'f' || k == 'c') why = "garden beds";
                            if (why != null) break;
                            lo = Math.Min(lo, gy);
                            hi = Math.Max(hi, gy);
                            if (hi - lo > 2) { why = "not level"; break; }
                            Block g = ba.GetBlock(new BlockPos(x, gy, z, 0), BlockLayersAccess.Solid);
                            if (g.Fertility > 0) soil++;
                        }
                    if (why == null && soil < cells * 3 / 4) why = "little soil";
                    if (why == null)
                    {
                        string blocked = WorkBlocked(new BlockPos((x0 + x1) / 2, lo + 1, (z0 + z1) / 2, 0), ForPlayer(o));
                        if (blocked != null) why = blocked;
                    }
                    if (why != null) { lastWhy = why; continue; }
                    int[] box = { x0, lo - 1, z0, x1, hi + 9, z1 };
                    job.Status = "site " + BoxText(box) + " (" + w + "x" + d + ", ground " + lo + (hi > lo ? "–" + hi : "") + ", soil "
                        + (soil * 100 / Math.Max(1, cells)) + "%, " + (int)Math.Round(HorizDist(new Vec3d(cx, 0, cz), new Vec3d((x0 + x1) / 2.0, 0, (z0 + z1) / 2.0))) + " m from " + cx + " " + cz + ")";
                    yield break;
                }
                yield return 0.02;
            }
            throw new TaskFail("no place for an orchard of " + w + "x" + d + " within " + rmax + " m of " + cx + " " + cz + " (" + looked + " looked at; last: " + (lastWhy ?? "none") + ")");
        }

        /// <summary>orchard debug pos=<any part> state=ripe|fruiting|flowering|empty|dormant (test servers only, by
        /// claudebot-debug.txt): the whole tree to that state as the season would set it.</summary>
        string OrchardDebug(JObject o)
        {
            if (!File.Exists(Path.Combine(GamePaths.DataPath, "claudebot-debug.txt"))) throw new TaskFail("debug orders are off on this server");
            Vec3d v = TargetOf(o);
            var p = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var be = ba.GetBlockEntity(p) as BlockEntityFruitTreePart;
            if (be == null) throw new TaskFail("no fruit tree part at " + P(p));
            BlockPos root = be.RootOff == null ? p : p.AddCopy(be.RootOff.X, be.RootOff.Y, be.RootOff.Z);
            var rbe = ba.GetBlockEntity(root) as BlockEntityFruitTreeBranch;
            FruitTreeRootBH rb = rbe == null ? null : rbe.GetBehavior<FruitTreeRootBH>();
            if (rb == null) throw new TaskFail("no root behaviour at " + P(root));
            string want = ((string)o["state"] ?? "ripe").ToLowerInvariant();
            EnumFruitTreeState st;
            switch (want)
            {
                case "ripe": st = EnumFruitTreeState.Ripe; break;
                case "fruiting": st = EnumFruitTreeState.Fruiting; break;
                case "flowering": st = EnumFruitTreeState.Flowering; break;
                case "empty": st = EnumFruitTreeState.Empty; break;
                case "dormant": st = EnumFruitTreeState.Dormant; break;
                case "young": st = EnumFruitTreeState.Young; break;
                case "dead": st = EnumFruitTreeState.Dead; break;
                default: throw new TaskFail("state=ripe|fruiting|flowering|empty|dormant|young|dead");
            }
            if (st == EnumFruitTreeState.Dead && be.PartType == EnumTreePartType.Cutting)
            {
                be.FoliageState = EnumFoliageState.Dead;           // as a cutting that did not take (FruitTreeGrowingBranchBH)
                be.MarkDirty(true);
            }
            double now = sapi.World.Calendar.TotalDays;
            int n = 0;
            foreach (var kv in TreeKinds(rb))
            {
                if (st == EnumFruitTreeState.Ripe) kv.Value.State = EnumFruitTreeState.Fruiting;       // the picked flags reset first
                kv.Value.State = st;
                kv.Value.lastStateChangeTotalDays = now;
                n++;
            }
            if (o["planted"] != null) rb.TreePlantedTotalDays = now - (double)o["planted"];
            rbe.MarkDirty(true);
            return "tree at " + P(root) + ": " + n + " kind(s) now " + st;
        }

        IEnumerable<object> OrchardSkill(JObject o)
        {
            IEnumerable<object> steps = OrchardAct(o);
            string zone = (string)o["zone"];
            return string.IsNullOrEmpty(zone) ? steps : ZoneTagged(steps, zone);
        }

        /// <summary>The answer (well or not) ends with [zone=ID]: the routine that keeps the orchard knows it is that
        /// zone's, whoever reads the bot's events (orchardwork.py).</summary>
        IEnumerable<object> ZoneTagged(IEnumerable<object> inner, string zone)
        {
            IEnumerator<object> e = inner.GetEnumerator();
            while (true)
            {
                object cur;
                try
                {
                    if (!e.MoveNext()) break;
                    cur = e.Current;
                }
                catch (TaskFail f)
                {
                    throw new TaskFail(f.Message + " [zone=" + zone + "]");
                }
                yield return cur;
            }
            job.Status = (job.Status ?? "done") + " [zone=" + zone + "]";
        }

        IEnumerable<object> OrchardAct(JObject o)
        {
            string act = ((string)o["act"] ?? "").ToLowerInvariant();
            if (act.Length == 0)
            {
                string text = ((string)o["text"] ?? "look").Trim();
                act = (text.Split(' ')[0]).ToLowerInvariant();
            }
            switch (act)
            {
                case "look":
                case "осмотр":
                    return OrchardLook(o);
                case "pick":
                case "собрать":
                    return OrchardPick(o);
                case "cut":
                case "черенки":
                    return OrchardCut(o);
                case "plant":
                case "посадить":
                    return OrchardPlant(o);
                case "graft":
                case "привить":
                    return OrchardGraft(o);
                case "clear":
                    return OrchardClear(o);
                case "site":
                    return OrchardSite(o);
                case "debug":
                    return OrchardDebugSteps(o);
            }
            throw new TaskFail("orchard look|pick|cut|plant|graft|clear|site [box=x1,y1,z1,x2,y2,z2 | x= z= r=]");
        }

        IEnumerable<object> OrchardDebugSteps(JObject o)
        {
            job.Status = OrchardDebug(o);
            yield break;
        }
    }
}
