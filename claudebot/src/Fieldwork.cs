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
    /// Mowing grass with a scythe and crafting by the game's grid recipes.
    /// Mowing is the scythe's own work (ItemScythe/ItemShears) done for a non-player: a swing is held about a
    /// second, cuts the grass it hits and up to five more around it (one durability each), leaves short grass
    /// that grows back, and drops dry grass. The game hands tool-only drops to players alone, so they are made here.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation ScytheSound = new AssetLocation("game:sounds/tool/scythe1");
        static readonly AssetLocation CraftSound = new AssetLocation("game:sounds/player/build");

        /// <summary>
        /// Uncut tall grass, under snow too (the scythe also takes crops and reeds; reeds only when asked: what=coopersreed).
        /// 15.10: winter grass is tallgrass-*-snow3, and Аве walked to the meadows every minute or two to cut nothing.
        /// </summary>
        static bool IsMowable(Block b)
        {
            if (b == null || b.Id == 0 || b.Code == null) return false;
            string p = b.Code.Path;
            if (!p.StartsWith("tallgrass-") && !p.StartsWith("frostedtallgrass-")) return false;
            return !p.Contains("-eaten");
        }

        /// <summary>
        /// Grass under snow (cover snow, snow2, snow3), as the game has it: a hit only knocks the snow off and the grass
        /// stays (BlockBehaviorBreakSnowFirst); the scythe takes none of it (disallowedSuffixes snow2/snow3, and on light
        /// snow its trim leaves eaten grass without dry grass); a knife cuts it at once (CuttableTallGrass comes first).
        /// </summary>
        static bool Snowy(Block b) => b != null && b.snowLevel > 0 && b.notSnowCovered != null && b.notSnowCovered.Id != b.Id;

        /// <summary>A hit that knocks the snow off a tuft, as BreakSnowFirst does for a player: the grass under it stays.</summary>
        bool KnockSnow(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(p);
            if (!Snowy(b)) return false;
            sapi.World.SpawnCubeParticles(p, new Vec3d(p.X + 0.5, p.Y + 0.3, p.Z + 0.5), 0.3f, 4, 0.4f);   // the snow's own bits
            ba.SetBlock(b.notSnowCovered.BlockId, p);
            ba.MarkBlockDirty(p);
            sapi.World.PlaySoundAt(SnowSound, p, 0.5, null, true, 32f, 1f);
            return true;
        }

        /// <summary>
        /// Grown reeds of a kind (coopersreed: cattails, papyrus, tule, brownsedge; "reed" for any): tallplant-{kind}-
        /// {habitat}-normal-{cover}. Cut ones (-harvested-) keep their root and grow back.
        /// </summary>
        static bool IsReedToCut(Block b, string kind)
        {
            if (b == null || b.Id == 0 || b.Code == null) return false;
            string p = b.Code.Path;
            if (!p.StartsWith("tallplant-") || !p.Contains("-normal-")) return false;
            return kind == "reed" || kind == "tallplant" || p.StartsWith("tallplant-" + kind + "-");
        }

        bool MowOne(BlockPos p, System.Func<Block, bool> mowable, EnumTool tool = EnumTool.Scythe)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(p);
            if (!mowable(b)) return false;
            var at = new Vec3d(p.X + 0.5, p.Y + 0.3, p.Z + 0.5);
            if (b.Code.Path.StartsWith("tallplant-"))
            {
                // As BlockReeds.OnBlockBroken for a player with a knife, sickle or scythe: the tops drop and the
                // root stays (the cut block grows back by itself); without a player the game would pull out the root.
                if (b.Drops != null)
                {
                    foreach (BlockDropItemStack d in b.Drops)
                    {
                        ItemStack st = d == null ? null : d.GetNextItemStack(1f);
                        if (st != null) sapi.World.SpawnItemEntity(st, at);
                    }
                }
                string[] rp = b.Code.Path.Split('-');
                Block stub = rp.Length == 5 ? sapi.World.GetBlock(new AssetLocation(b.Code.Domain, "tallplant-" + rp[1] + "-land-harvested-" + rp[4])) : null;
                ba.SetBlock(stub != null ? stub.BlockId : 0, p);
                ba.MarkBlockDirty(p);
                sapi.World.SpawnCubeParticles(p, at, 0.3f, 3, 0.4f);
                return true;
            }
            if (b.Drops != null)
            {
                foreach (BlockDropItemStack d in b.Drops)
                {
                    if (d == null || (d.Tool != null && d.Tool != tool)) continue;
                    ItemStack st = d.GetNextItemStack(1f);
                    if (st != null) sapi.World.SpawnItemEntity(st, at);
                }
            }
            // Trim mode, the scythe's and the knife's alike: only the top is cut, short grass stays and grows back into
            // what it was (the land round a village stays green, and its grass comes again for the next mowing).
            string[] parts = b.Code.Path.Split('-');
            Block cut = parts.Length == 3 ? sapi.World.GetBlock(new AssetLocation(b.Code.Domain, parts[0] + "-eaten-" + parts[2])) : null;
            if (cut != null && cut.Id != b.Id)
            {
                ba.SetBlock(cut.BlockId, p);
                var bet = ba.GetBlockEntity(p) as BlockEntityTransient;
                if (bet != null) bet.ConvertToOverride = (Snowy(b) ? b.notSnowCovered : b).Code.ToShortString();   // grows back snowless
            }
            else ba.SetBlock(0, p);
            ba.MarkBlockDirty(p);
            sapi.World.SpawnCubeParticles(p, at, 0.3f, 3, 0.4f);
            return true;
        }

        /// <summary>What a swing at `hit` reaches besides it: the grass one block around, nearest first.</summary>
        List<BlockPos> SwingReach(BlockPos hit, string forPlayer, System.Func<Block, bool> mowable, System.Func<BlockPos, bool> within = null)
        {
            var around = new List<BlockPos>();
            for (int dx = -1; dx <= 1; dx++)
            {
                for (int dy = -1; dy <= 1; dy++)
                {
                    for (int dz = -1; dz <= 1; dz++)
                    {
                        if (dx == 0 && dy == 0 && dz == 0) continue;
                        BlockPos p = hit.AddCopy(dx, dy, dz);
                        if ((within == null || within(p)) && mowable(sapi.World.BlockAccessor.GetBlock(p)) && WorkBlocked(p, forPlayer) == null) around.Add(p);
                    }
                }
            }
            // Ties in a fixed order: the snow is knocked off the very tufts the swing then takes.
            around.Sort((a, b) =>
            {
                int c = (Sq(a.X - hit.X) + Sq(a.Y - hit.Y) + Sq(a.Z - hit.Z)).CompareTo(Sq(b.X - hit.X) + Sq(b.Y - hit.Y) + Sq(b.Z - hit.Z));
                if (c == 0) c = a.Y.CompareTo(b.Y);
                if (c == 0) c = a.X.CompareTo(b.X);
                return c != 0 ? c : a.Z.CompareTo(b.Z);
            });
            return around;
        }

        /// <summary>One swing: the grass hit and up to five more one block around it, nearest first.</summary>
        int MowSwing(BlockPos hit, ItemSlot scythe, string forPlayer, System.Func<Block, bool> mowable, System.Func<BlockPos, bool> within = null)
        {
            int n = MowOne(hit, mowable) ? 1 : 0;
            List<BlockPos> around = SwingReach(hit, forPlayer, mowable, within);
            int extra = 0;
            foreach (BlockPos p in around)
            {
                if (extra >= 5 || scythe.Empty) break;
                if (!MowOne(p, mowable)) continue;
                extra++;
                n++;
                scythe.Itemstack.Collectible.DamageItem(sapi.World, bot, scythe);
            }
            scythe.MarkDirty();
            SyncGear();
            return n;
        }

        /// <summary>A knife's cut: the top of the one tuft hit (stone age: no scythe yet), one durability.</summary>
        int KnifeCut(BlockPos hit, ItemSlot knife, System.Func<Block, bool> mowable)
        {
            if (!MowOne(hit, mowable, EnumTool.Knife)) return 0;
            knife.Itemstack.Collectible.DamageItem(sapi.World, bot, knife);
            knife.MarkDirty();
            SyncGear();
            return 1;
        }

        /// <summary>Whether a tool or item could be fetched (in hand or bag, lying within r, in a container nearby).</summary>
        bool CanFetch(string what, int r = 16)
        {
            var match = Matcher(what);
            if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) return true;
            for (int i = 0; i < bag.Count; i++) if (!bag[i].Empty && match(bag[i].Itemstack)) return true;
            if (GroundItems(bot.ServerPos.XYZ, r, match).Count > 0) return true;
            return NearestContainerWith(bot.ServerPos.XYZ, Math.Min(r, 16), match) != null;
        }

        static long Key(BlockPos p) => ((long)p.X << 36) ^ ((long)p.Y << 24) ^ p.Z;

        /// <summary>A dry cell of the bank, within the arm's reach of a plant one cannot walk to (in the water), that the bot
        /// gets to on foot; the nearest to the plant, or null.</summary>
        BlockPos BankFor(BlockPos plant)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var aim = new Vec3d(plant.X + 0.5, plant.Y + 0.3, plant.Z + 0.5);
            BlockPos best = null;
            double bestD = double.MaxValue;
            int tests = 0;
            for (int dx = -3; dx <= 3; dx++)
                for (int dz = -3; dz <= 3; dz++)
                    for (int dy = -1; dy <= 2; dy++)
                    {
                        var c = new BlockPos(plant.X + dx, plant.Y + dy, plant.Z + dz, 0);
                        double d = Math.Abs(dx) + Math.Abs(dz) + Math.Abs(dy) * 0.5;
                        if (d >= bestD || !Standable(c) || ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0) continue;
                        if (EyeAt(Center(c)).DistanceTo(aim) > Reach - 0.3) continue;
                        if (++tests > 8 || !PathExists(bot.ServerPos.XYZ, Center(c), 0)) continue;
                        best = c;
                        bestD = d;
                    }
            return best;
        }

        IEnumerable<object> MowSkill(JObject o)
        {
            var bounds = o["box"] as JArray;
            if (o["box"] != null && (bounds == null || bounds.Count != 6)) throw new TaskFail("mow box requires six coordinates");
            if (bounds != null) for (int i=0;i<3;i++)
                if ((int)bounds[i] > (int)bounds[i+3]) throw new TaskFail("mow box bounds reversed");
            System.Func<BlockPos, bool> within = p => bounds == null ||
                (p.X >= (int)bounds[0] && p.X <= (int)bounds[3] && p.Y >= (int)bounds[1] && p.Y <= (int)bounds[4] && p.Z >= (int)bounds[2] && p.Z <= (int)bounds[5]);
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int r = Math.Min(24, (int?)o["r"] ?? 12);
            int maxSwings = (int?)o["swings"] ?? 100000;        // by default until the scythe breaks or the grass ends
            string forPlayer = ForPlayer(o);
            // what=coopersreed (papyrus, tule, reed...): reeds instead of grass, and their tops are what to pick up.
            string kind = o["what"] == null ? null : ((string)o["what"]).ToLowerInvariant();
            System.Func<Block, bool> mowable = kind == null ? (System.Func<Block, bool>)IsMowable : (b => IsReedToCut(b, kind));
            string noun = kind == null ? "tall grass" : kind;
            System.Func<ItemStack, bool> isDryGrass = Matcher(kind == null ? "drygrass" : "tops");
            int had = CountCarried(isDryGrass);
            // No scythe (the stone age): a knife cuts a tuft at a time, as a player does.
            bool knife = !CanFetch("scythe") && CanFetch("knife");
            EnumTool tool = knife ? EnumTool.Knife : EnumTool.Scythe;
            // Grass under snow (winter): the scythe cuts only grass the snow is knocked off first, a hit a tuft; a knife cuts it as it is.
            bool knock = kind == null && !knife;
            System.Func<Block, bool> cuts = knock ? (b => IsMowable(b) && !Snowy(b)) : mowable;
            foreach (object s in Fetch(knife ? "knife" : "scythe")) yield return s;
            int swings = 0, cut = 0, knocked = 0;
            string end = null;
            var skip = new HashSet<long>();
            IBlockAccessor mba = sapi.World.BlockAccessor;
            // Under the open sky the bot mows what grows under the open sky: grass in a cave below (one sealed with a layer
            // of earth, say) is out of a walker's reach, and walking at it got the bot stuck over the cave's roof.
            // Open is under no roof of ground, rock or a building: a crown over it (leaves, a trunk), a reed's own top, the
            // water over its foot keep it open (18.10 e267 Чеслава 0.9 m from the coopersreed under the pines of the bank:
            // «mowed 0 … within 8 m that I can walk to» at once, without a swing).
            System.Func<BlockPos, bool> skyOpen = q =>
            {
                int top = mba.GetRainMapHeightAt(q.X, q.Z);
                for (int y = q.Y + 1; y <= top && y <= q.Y + 32; y++)
                {
                    Block above = mba.GetBlock(new BlockPos(q.X, y, q.Z, 0), BlockLayersAccess.Solid);
                    if (above == null || above.Id == 0 || above.BlockMaterial == EnumBlockMaterial.Leaves || above.BlockMaterial == EnumBlockMaterial.Plant
                        || above.BlockMaterial == EnumBlockMaterial.Wood || above.Replaceable >= 6000) continue;
                    return false;
                }
                return true;
            };
            bool outdoors = skyOpen(FeetCell(bot.ServerPos.XYZ));
            System.Action<BlockPos> skipAround = q =>
            {
                foreach (BlockPos n in FindBlocks(Center(q), 3, 3, mowable, 64)) skip.Add(Key(n));
                skip.Add(Key(q));
            };
            while (swings < maxSwings)
            {
                ItemSlot scythe = bot.RightHandItemSlot;
                if (scythe.Empty || scythe.Itemstack.Collectible.Tool != tool) { end = "the " + (knife ? "knife" : "scythe") + " broke"; break; }
                BlockPos target = null;
                double best = double.MaxValue;
                foreach (BlockPos p in FindBlocks(center, r, 6, mowable, 400))
                {
                    if (!within(p) || skip.Contains(Key(p)) || (outdoors && !skyOpen(p))) continue;
                    // Grass with a block lying on it (a tuft sealed under a garden bed or a floor) is out of any arm's reach.
                    // 18.10 e275: Аве began mowing in the cellar (so not «outdoors»), picked the tufts in a sealed hollow under
                    // her farmland, stood on the bed right above them and walked at them round and round for minutes.
                    if (!Free(p.UpCopy())) continue;
                    double d = Center(p).DistanceTo(bot.ServerPos.XYZ);
                    if (d < best) { best = d; target = p; }
                }
                if (target == null) { end = "no more " + noun + " within " + r + " m" + (outdoors ? " that I can walk to" : ""); break; }
                if (WorkBlocked(target, forPlayer) != null) { skip.Add(Key(target)); continue; }
                // Only grass a walker gets to: no way there (a pit, behind a fence) and the patch round it is left as well —
                // unless a dry cell of the bank near it is, from which the arm reaches it (18.10 e207: the tule grows in the
                // water, and «no more tule within 8 m that I can walk to» while Вышата stood hungry 14 m off; a player
                // cuts it from the bank).
                BlockPos bank = null;
                // In the arm's reach from where it stands (a stem on the bank by the feet): cut from here, no walk at it.
                bool here = EyeAt(bot.ServerPos.XYZ).DistanceTo(new Vec3d(target.X + 0.5, target.Y + 0.3, target.Z + 0.5)) <= Reach - 0.3;
                if (!here && best > 3 && !PathExists(bot.ServerPos.XYZ, Center(target), 1))
                {
                    bank = BankFor(target);
                    if (bank == null)
                    {
                        skipAround(target);
                        yield return null;      // a search that finds nothing takes much of a tick: the next one in the next tick
                        continue;
                    }
                }
                bool reached = true;
                IEnumerator<object> walk = (here ? new List<object>() : WalkTo(Center(bank ?? target), bank != null ? 0.8 : 1.6)).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        reached = false;
                        break;
                    }
                    yield return walk.Current;
                }
                bool inReach = EyeAt(bot.ServerPos.XYZ).DistanceTo(new Vec3d(target.X + 0.5, target.Y + 0.3, target.Z + 0.5)) <= Reach - 0.3;
                // A walk that got it within the arm's reach did its work, whether or not it stood where it aimed.
                if (!inReach && (!reached || (bank == null ? bot.ServerPos.DistanceTo(Center(target)) > 2.6 : true)))
                { skipAround(target); continue; }
                var aim = new Vec3d(target.X + 0.5, target.Y + 0.3, target.Z + 0.5);
                // The tufts this swing takes (the one hit and the five nearest round it) still under snow.
                var snowy = new List<BlockPos>();
                if (knock)
                {
                    if (Snowy(mba.GetBlock(target))) snowy.Add(target);
                    List<BlockPos> reach = SwingReach(target, forPlayer, mowable, within);
                    for (int i = 0; i < reach.Count && i < 5; i++) if (Snowy(mba.GetBlock(reach[i]))) snowy.Add(reach[i]);
                }
                FaceTowards(aim);
                try
                {
                    bot.ServerControls.LeftMouseDown = true;        // the scythe swing, for everyone around
                    foreach (BlockPos q in snowy)
                    {
                        FaceTowards(new Vec3d(q.X + 0.5, q.Y + 0.3, q.Z + 0.5));
                        yield return 0.4;                           // snow on grass: resistance 0.3–0.4
                        if (KnockSnow(q)) knocked++;
                    }
                    if (snowy.Count > 0) FaceTowards(aim);
                    yield return 0.75;
                    sapi.World.PlaySoundAt(ScytheSound, bot, null, true, 16, 1f);
                    yield return 0.3;
                    cut += knife ? KnifeCut(target, bot.RightHandItemSlot, cuts) : MowSwing(target, bot.RightHandItemSlot, forPlayer, cuts, within);
                }
                finally
                {
                    if (bot != null) bot.ServerControls.LeftMouseDown = false;
                }
                swings++;
                yield return 0.3;
                // What fell out of reach of walking past: pick it up before moving on.
                bool full = false;
                foreach (EntityItem ei in GroundItems(aim, 3.5, isDryGrass))
                {
                    IEnumerator<object> pick = PickUp(ei).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!pick.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            full = f.Message.StartsWith("my bag is full");
                            break;
                        }
                        yield return pick.Current;
                    }
                    if (full) break;
                }
                if (full) { end = "my bag is full"; break; }
                if (swings % 5 == 0)
                {
                    ItemSlot s2 = bot.RightHandItemSlot;
                    string dur = s2.Empty ? "broken" : s2.Itemstack.Collectible.GetRemainingDurability(s2.Itemstack) + " left";
                    Progress("mowing: " + swings + " swings, " + cut + " " + noun + " cut" + (knocked > 0 ? " (snow knocked off " + knocked + ")" : "")
                        + ", picked up " + (CountCarried(isDryGrass) - had) + ", " + (knife ? "knife " : "scythe ") + dur);
                }
            }
            job.Status = "mowed " + cut + " " + noun + " in " + swings + " swings (" + (end ?? "done") + ")"
                + (knocked > 0 ? "; knocked the snow off " + knocked + " of them first" : "") + "; " + (kind == null ? "dry grass" : "tops") + " +"
                + (CountCarried(isDryGrass) - had) + " (" + CountCarried(isDryGrass) + " now); " + CarriedText();
        }

        // ---- crafting ----

        static readonly PropertyInfo GridRecipesProp = typeof(IWorldAccessor).GetProperty("GridRecipes");

        /// <summary>The game's grid recipes (a List in the API, hence reflection) whose output code contains `what`.</summary>
        List<GridRecipe> RecipesFor(string what)
        {
            var list = new List<GridRecipe>();
            var all = GridRecipesProp == null ? null : GridRecipesProp.GetValue(sapi.World) as System.Collections.IEnumerable;
            if (all == null) return list;
            string low = what.ToLowerInvariant();
            foreach (object o in all)
            {
                var r = o as GridRecipe;
                if (r == null || r.Output == null || r.Output.ResolvedItemStack == null || r.ResolvedIngredients == null) continue;
                string code = r.Output.ResolvedItemStack.Collectible.Code.Path.ToLowerInvariant();
                // A pie's slice is the pie cut (the slice skill); the grid's pieslice recipe needs a player's hands.
                if (r.Output.ResolvedItemStack.Collectible is BlockPie) continue;
                if (code.Contains(low)) list.Add(r);
            }
            // Whole words of the code first: «axe» is a part of «pickaxe-flint» — with an axe's word in some codes only those
            // (23.10: the first that could be made was taken, a pick for an axe when the bag held a pick's head).
            var words = list.FindAll(r => ("-" + r.Output.ResolvedItemStack.Collectible.Code.Path.ToLowerInvariant() + "-").Contains("-" + low + "-"));
            if (words.Count > 0) list = words;
            // The very code asked for: only what makes it (23.10 «Рудный Ключ»: Тихомир's «craft what=rope» made 3
            // ladder-rope-north of the two ropes his fishing pole wanted — «rope» is a word of the ladder's code).
            string bare = low.IndexOf(':') >= 0 ? low.Substring(low.IndexOf(':') + 1) : low;
            var exact = list.FindAll(r => r.Output.ResolvedItemStack.Collectible.Code.Path.ToLowerInvariant() == bare);
            if (exact.Count > 0) list = exact;
            // A recipe that takes the thing it makes (bait put on a fishing pole, the same pole out) last: the making first
            // (23.10 Тихомир's «craft what=fishingpole-simple-wood» was told it takes a pole and an earthworm).
            var order = new Dictionary<GridRecipe, int>();
            for (int i = 0; i < list.Count; i++) order[list[i]] = i;
            list.Sort((a, b) =>
            {
                int ta = TakesItsOutput(a) ? 1 : 0, tb = TakesItsOutput(b) ? 1 : 0;
                if (ta != tb) return ta.CompareTo(tb);
                string ca = a.Output.ResolvedItemStack.Collectible.Code.Path, cb = b.Output.ResolvedItemStack.Collectible.Code.Path;
                int sa = ca.StartsWith(low) ? 0 : 1, sb = cb.StartsWith(low) ? 0 : 1;
                if (sa != sb) return sa.CompareTo(sb);
                return ca.Length != cb.Length ? ca.Length.CompareTo(cb.Length) : order[a].CompareTo(order[b]);
            });
            return list;
        }

        /// <summary>The recipe takes in the very thing it gives out (baiting a pole, a repair): no making of it.</summary>
        static bool TakesItsOutput(GridRecipe r)
        {
            ItemStack outSt = r.Output.ResolvedItemStack;
            foreach (CraftingRecipeIngredient ing in r.ResolvedIngredients)
            {
                if (ing == null || ing.IsTool) continue;
                if (ing.ResolvedItemStack != null && ing.ResolvedItemStack.Collectible.Code.Equals(outSt.Collectible.Code)) return true;
                if (ing.SatisfiesAsIngredient(outSt, false)) return true;
            }
            return false;
        }

        /// <summary>
        /// A liquid container the recipe wants something in (water in a bucket for dough): it is checked and emptied by the
        /// container itself (BlockLiquidContainerBase.MatchesForCrafting / OnConsumedByCrafting), and stays.
        /// </summary>
        static bool LiquidIngredient(GridRecipe r, CraftingRecipeIngredient ing, ItemStack st)
        {
            if (!(st.Collectible is BlockLiquidContainerBase)) return false;
            JsonObject ra = ing.RecipeAttributes;
            if (ra != null && ra.Exists && ra["requiresContent"].Exists) return true;
            JsonObject ga = r.Attributes;
            return ga != null && ga.Exists && ga["liquidContainerProps"].Exists;
        }

        /// <summary>The slots a craft takes from: the bag and both hands, matching the observed inventory.</summary>
        List<ItemSlot> CraftSlots()
        {
            var slots = new List<ItemSlot>();
            for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            if (!bot.RightHandItemSlot.Empty) slots.Add(bot.RightHandItemSlot);
            if (!bot.LeftHandItemSlot.Empty) slots.Add(bot.LeftHandItemSlot);
            return slots;
        }

        /// <summary>How much a quenched piece gained (power and durability): such a one goes into a craft first.</summary>
        static float Hardened(ItemStack st) => st == null ? 0 : st.Attributes.GetFloat("powervalue") + st.Attributes.GetFloat("durationbonus");

        /// <summary>
        /// Takes one craft's ingredients out of the bag and the hand (or only checks, when dryRun); tools lose durability.
        /// used: what went in, one entry a slot (the game builds the output from it). Of several alike the quenched one
        /// first (14.10: a hammer head tempered and quenched three times, another fresh one beside it in the bag).
        /// </summary>
        bool TakeIngredients(GridRecipe r, bool dryRun, List<ItemStack> used = null, JObject heat = null)
        {
            List<ItemSlot> slots = CraftSlots();
            var byHard = new List<ItemSlot>(slots);
            // A kept material last (Materials.cs, 15.11: the game's clay-* of mudbricks, roofing, cobblestone took the bag's
            // first clay — fire clay too, which is kept for the oven and fire bricks): red and blue clay go in first.
            string made = r.Output == null || r.Output.Code == null ? null : r.Output.Code.Path;
            for (int i = 1; i < byHard.Count; i++)          // stable: the bag's order among the equal
            {
                ItemSlot s = byHard[i];
                int rs = s.Empty ? 0 : Materials.Rank(CodeOf(s.Itemstack), made);
                int j = i - 1;
                while (j >= 0)
                {
                    int rj = byHard[j].Empty ? 0 : Materials.Rank(CodeOf(byHard[j].Itemstack), made);
                    if (!(rj > rs || (rj == rs && Hardened(byHard[j].Itemstack) < Hardened(s.Itemstack)))) break;
                    byHard[j + 1] = byHard[j];
                    j--;
                }
                byHard[j + 1] = s;
            }
            slots = byHard;
            var left = new int[slots.Count];
            for (int i = 0; i < slots.Count; i++) left[i] = slots[i].Empty ? 0 : slots[i].StackSize;
            var toolSlots = new List<ItemSlot>();
            var toolCost = new List<int>();
            var liquidSlots = new List<ItemSlot>();
            var liquidIngs = new List<CraftingRecipeIngredient>();
            foreach (CraftingRecipeIngredient ing in r.ResolvedIngredients)
            {
                if (ing == null) continue;
                int need = ing.IsTool ? 1 : ing.Quantity;
                bool found = false;
                for (int i = 0; i < slots.Count && need > 0; i++)
                {
                    if (left[i] == 0 || !ing.SatisfiesAsIngredient(slots[i].Itemstack, false)) continue;
                    if (!ing.IsTool && !HeatRequirement(slots[i].Itemstack, heat)) continue;
                    // What the game checks besides the code: water in the bucket, enough durability, a pie big enough.
                    if (!ing.IsTool && !slots[i].Itemstack.Collectible.MatchesForCrafting(slots[i].Itemstack, r, ing)) continue;
                    if (!ing.IsTool && LiquidIngredient(r, ing, slots[i].Itemstack))
                    {
                        if (liquidSlots.Contains(slots[i])) continue;
                        liquidSlots.Add(slots[i]);
                        liquidIngs.Add(ing);
                        need = 0;
                        break;
                    }
                    if (ing.IsTool)
                    {
                        toolSlots.Add(slots[i]);
                        toolCost.Add(ing.ToolDurabilityCost);
                        found = true;
                        need = 0;
                        break;
                    }
                    int take = Math.Min(need, left[i]);
                    left[i] -= take;
                    need -= take;
                }
                if (ing.IsTool && !found && !bot.RightHandItemSlot.Empty && ing.SatisfiesAsIngredient(bot.RightHandItemSlot.Itemstack, false))
                {
                    toolSlots.Add(bot.RightHandItemSlot);
                    toolCost.Add(ing.ToolDurabilityCost);
                    need = 0;
                }
                if (need > 0) return false;
            }
            if (dryRun) return true;
            if (used != null)
            {
                foreach (ItemSlot ts in toolSlots) if (!ts.Empty) used.Add(ts.Itemstack.Clone());
                foreach (ItemSlot ls in liquidSlots) if (!ls.Empty) used.Add(ls.Itemstack.Clone());   // still full, as the grid had it
            }
            for (int k = 0; k < liquidSlots.Count; k++)
            {
                // The container gives up its litres and stays (null player: the liquid path does not use it).
                ItemSlot ls = liquidSlots[k];
                ls.Itemstack.Collectible.OnConsumedByCrafting(new ItemSlot[] { ls }, ls, r, liquidIngs[k], null, 1);
                ls.MarkDirty();
            }
            for (int i = 0; i < slots.Count; i++)
            {
                int n = (slots[i].Empty ? 0 : slots[i].StackSize) - left[i];
                if (n > 0)
                {
                    if (used != null)
                    {
                        ItemStack went = slots[i].Itemstack.Clone();
                        went.StackSize = n;
                        used.Add(went);
                    }
                    slots[i].TakeOut(n);
                    slots[i].MarkDirty();
                }
            }
            for (int k = 0; k < toolSlots.Count; k++)
            {
                ItemSlot ts = toolSlots[k];
                if (!ts.Empty) ts.Itemstack.Collectible.DamageItem(sapi.World, bot, ts, toolCost[k]);
            }
            SaveBag();
            SyncGear();
            return true;
        }

        static string NeedsText(GridRecipe r)
        {
            var need = new Dictionary<string, int>();
            foreach (CraftingRecipeIngredient ing in r.ResolvedIngredients)
            {
                if (ing == null) continue;
                string name = ing.ResolvedItemStack != null ? ing.ResolvedItemStack.Collectible.Code.Path : (ing.Code == null ? "?" : ing.Code.Path);
                if (ing.IsTool) name += " (tool)";
                int c;
                need.TryGetValue(name, out c);
                need[name] = c + (ing.IsTool ? 1 : ing.Quantity);
            }
            return Summary(need);
        }

        /// <summary>Pieces missing in all, from Lacks' «code xN» (a tool counts 1).</summary>
        static int LackPieces(List<string> lacks)
        {
            int n = 0;
            foreach (string s in lacks)
            {
                int at = s.LastIndexOf(" x", StringComparison.Ordinal);
                int k;
                n += at >= 0 && int.TryParse(s.Substring(at + 2), out k) ? k : 1;
            }
            return n;
        }

        /// <summary>Something carried is one of the recipe's ingredients (a tool aside).</summary>
        bool CarriesSomeOf(GridRecipe r)
        {
            List<ItemSlot> slots = CraftSlots();
            foreach (CraftingRecipeIngredient ing in r.ResolvedIngredients)
            {
                if (ing == null || ing.IsTool) continue;
                foreach (ItemSlot s in slots)
                    if (!s.Empty && ing.SatisfiesAsIngredient(s.Itemstack, false)) return true;
            }
            return false;
        }

        /// <summary>
        /// What of a recipe the bag and the right hand have not enough of: shared out as the craft takes it,
        /// so a thing three cells of the grid want is short by what the three together lack (a hay bed: 3 bales).
        /// </summary>
        List<string> Lacks(GridRecipe r)
        {
            List<ItemSlot> slots = CraftSlots();
            var left = new int[slots.Count];
            for (int i = 0; i < slots.Count; i++) left[i] = slots[i].Empty ? 0 : slots[i].StackSize;
            var shortBy = new Dictionary<string, int>();
            var order = new List<string>();
            foreach (CraftingRecipeIngredient ing in r.ResolvedIngredients)
            {
                if (ing == null) continue;
                string name = (ing.ResolvedItemStack != null ? ing.ResolvedItemStack.Collectible.Code.Path : (ing.Code == null ? "?" : ing.Code.Path))
                    + (ing.IsTool ? " (tool)" : "");
                int need = ing.IsTool ? 1 : ing.Quantity;
                for (int i = 0; i < slots.Count && need > 0; i++)
                {
                    if (left[i] == 0 || !ing.SatisfiesAsIngredient(slots[i].Itemstack, false)) continue;
                    int take = ing.IsTool ? 1 : Math.Min(need, left[i]);
                    if (!ing.IsTool) left[i] -= take;
                    need -= take;
                }
                if (need > 0 && ing.IsTool && !bot.RightHandItemSlot.Empty && ing.SatisfiesAsIngredient(bot.RightHandItemSlot.Itemstack, false)) need = 0;
                if (need <= 0) continue;
                int had;
                if (!shortBy.TryGetValue(name, out had)) order.Add(name);
                shortBy[name] = had + need;
            }
            var lacks = new List<string>();
            foreach (string name in order) lacks.Add(name.EndsWith(" (tool)") ? name : name + " x" + shortBy[name]);
            return lacks;
        }

        /// <summary>The ore a recipe would take from what the bot carries (the one TakeIngredients takes first), or null.</summary>
        ItemStack OreUsedBy(GridRecipe r)
        {
            foreach (CraftingRecipeIngredient ing in r.ResolvedIngredients)
            {
                if (ing == null || ing.IsTool) continue;
                foreach (ItemSlot s in CraftSlots())
                {
                    if (!s.Empty && s.Itemstack.Collectible is ItemOre && ing.SatisfiesAsIngredient(s.Itemstack, false)) return s.Itemstack;
                }
            }
            return null;
        }

        static bool craftOutputWarned;

        /// <summary>
        /// The output as the game's crafting grid makes it (RecipeBase.GenerateOutputStack): attributes copied from an
        /// ingredient (copyAttributesFrom), then OnCreatedByCrafting of the output — the quenched head's power and
        /// durability on the tool (recipeAttributes applyquenchablebuffs), nuggets by the ore. 14.10: the mod cloned the
        /// bare output, and Михаил's hammers lost the quenching of their heads on the haft. Null when the game's way fails.
        /// </summary>
        ItemStack CraftOutput(GridRecipe r, List<ItemStack> used)
        {
            try
            {
                var ins = new ItemSlot[used.Count];
                for (int i = 0; i < used.Count; i++) ins[i] = new DummySlot(used[i]);
                var outSlot = new DummySlot();
                r.GenerateOutputStack(ins, outSlot);
                return outSlot.Itemstack;
            }
            catch (Exception e)
            {
                if (!craftOutputWarned) sapi.Logger.Warning("[ClaudeBot] craft output of " + r.Output.Code + " the game's way failed, plain copy instead: " + e.Message);
                craftOutputWarned = true;
                return null;
            }
        }

        IEnumerable<object> CraftSkill(JObject o)
        {
            string what = What(o, null);
            int want = (int?)o["n"] ?? 100000;          // by default as many as the bag allows
            List<GridRecipe> recipes = RecipesFor(what);
            string workRecipe = (string)o["workRecipe"];
            JObject heat = o["heatRequirement"] as JObject;
            if (workRecipe != null) recipes.RemoveAll(r => WorkRecipeCatalog.Id(r) != workRecipe);
            if (recipes.Count == 0) throw new TaskFail("I know no recipe that makes " + what);
            GridRecipe recipe = null;
            foreach (GridRecipe r in recipes)
            {
                if (TakeIngredients(r, true, heat: heat)) { recipe = r; break; }
            }
            if (recipe == null)
            {
                // The recipe the bag comes nearest to, and what it lacks (a knife's blade is there, its stick is not...).
                // Nearest: one the bag has some of first, then the fewest kinds and pieces missing (23.10 «Рудный Ключ»: Ратмир
                // with 3 cattail tops was told rope «takes wildvine x3» — the first of four ways, as near as the tops by kinds
                // missing — while the tops' way wanted only 3 more). The other ways are named too.
                GridRecipe nearest = null;
                List<string> lacks = null;
                double best = double.MaxValue;
                foreach (GridRecipe r in recipes)
                {
                    List<string> l = Lacks(r);
                    double score = (TakesItsOutput(r) ? 5000 : 0) + (CarriesSomeOf(r) ? 0 : 1000) + l.Count * 100 + LackPieces(l);
                    if (score < best) { best = score; nearest = r; lacks = l; }
                }
                var others = new List<string>();
                foreach (GridRecipe r in recipes)
                {
                    if (r == nearest || others.Count >= 4
                        || !r.Output.ResolvedItemStack.Collectible.Code.Equals(nearest.Output.ResolvedItemStack.Collectible.Code)) continue;
                    string t = NeedsText(r);
                    if (t != NeedsText(nearest) && !others.Contains(t)) others.Add(t);
                }
                throw new TaskFail("not enough for " + nearest.Output.ResolvedItemStack.Collectible.Code.ToShortString()
                    + ": it takes " + NeedsText(nearest) + "; missing " + string.Join(", ", lacks.ToArray())
                    + (others.Count > 0 ? " (other ways: " + string.Join(" | ", others.ToArray()) + ")" : "") + "; " + CarriedText());
            }
            string outCode = recipe.Output.ResolvedItemStack.Collectible.Code.ToShortString();
            int qty = Math.Max(1, recipe.Output.Quantity);
            // A thing that does not stack (a tool, a firestarter) one by default: «as many as the bag allows» is for planks
            // and firewood — 21.10 lab, Никита's «craft what=firestarter» made 3, each a place of his bag.
            if (o["n"] == null && recipe.Output.ResolvedItemStack.Collectible.MaxStackSize <= 1) want = qty;
            // A batch at a time, as a player shift-clicks the output: as many as one stack of it takes (the player, 10.10:
            // the bots crafted one by one, 0.8 s each).
            int perBatch = Math.Max(qty, recipe.Output.ResolvedItemStack.Collectible.MaxStackSize);
            int made = 0;
            bool full = false;
            while (!full && made < want)
            {
                if (!TakeIngredients(recipe, true, heat: heat))
                {
                    // This variant's ingredients ran out: another recipe of the same thing that the bag still has (19.10:
                    // Михаил's «craft chest-east n=5» made the chest of his one copper nail and stopped, 4 iron nails in the bag).
                    GridRecipe next = null;
                    foreach (GridRecipe r in recipes)
                    {
                        if (r == recipe || r.Output.ResolvedItemStack.Collectible.Code.ToShortString() != outCode) continue;
                        if (TakeIngredients(r, true, heat: heat)) { next = r; break; }
                    }
                    if (next == null) break;
                    recipe = next;
                    qty = Math.Max(1, recipe.Output.Quantity);
                    perBatch = Math.Max(qty, recipe.Output.ResolvedItemStack.Collectible.MaxStackSize);
                }
                // Crafting is the inventory grid: hands busy for a moment, no tool swing.
                PlayAnim("interactstatic");
                yield return 0.8;
                StopAnim("interactstatic");
                int batch = 0;
                while (made < want && batch + qty <= perBatch)
                {
                    // Nuggets crushed from ore with a hammer: as many as the ore holds (the game's ItemNugget.OnCreatedByCrafting:
                    // its metalUnits / 5, a medium native copper ore 4), not the recipe's 1 (11.10 the sandbox gave 1 a chunk).
                    int got = qty;
                    if (recipe.Output.ResolvedItemStack.Collectible is ItemNugget)
                    {
                        ItemStack ore = OreUsedBy(recipe);
                        if (ore != null) got = Math.Max(1, ore.ItemAttributes["metalUnits"].AsInt(5) / 5);
                    }
                    var used = new List<ItemStack>();
                    if (!TakeIngredients(recipe, false, used, heat)) break;
                    ItemStack result = CraftOutput(recipe, used);
                    if (result == null)
                    {
                        result = recipe.Output.ResolvedItemStack.Clone();
                        result.StackSize = got;
                    }
                    got = result.StackSize;
                    made += got;
                    batch += qty;
                    ItemStack rest = PutInBag(result);
                    // A tool just made is wanted in hand, not by the feet: room made for it (the knife after its blade, 20.10).
                    // So is any single piece made (21.10 lab: Любава's firestarter, bag full of dry grass, went to the ground).
                    if (rest != null && (rest.Collectible.Tool != null || rest.Collectible.MaxStackSize <= 4)
                        && MakeRoom(st => st.Collectible == rest.Collectible)) rest = PutInBag(rest);
                    if (rest != null)
                    {
                        // not «put down on purpose»: a plain pickup takes it back at once (she tried in 15 s and was told
                        // «left what I put down myself», then gave up on it)
                        PutDown(rest, bot.ServerPos.XYZ.Add(Math.Sin(bot.ServerPos.Yaw) * 0.5, 0, Math.Cos(bot.ServerPos.Yaw) * 0.5), 0);
                        Progress("my bag is full: put " + rest.StackSize + " " + outCode + " on the ground");
                        full = true;
                        break;
                    }
                }
                if (batch == 0) break;
                sapi.World.PlaySoundAt(CraftSound, bot, null, true, 12, 0.5f);
                Progress("crafted " + made + " " + outCode);
            }
            // Nuggets with n= stop at n, the ore of other grades and rocks left (22.10 e444: Михаил's three crafts of n=5 took
            // 2 chunks each, and he said «всю руду раздробил» with 3 rich chunks in the bag): the chunks left, said.
            string oreLeft = "";
            if (recipe.Output.ResolvedItemStack.Collectible is ItemNugget)
            {
                int chunks = 0;
                foreach (ItemSlot s in CraftSlots())
                {
                    if (s.Empty || !(s.Itemstack.Collectible is ItemOre)) continue;
                    foreach (GridRecipe r in recipes)
                    {
                        if (r.Output.ResolvedItemStack.Collectible.Code.ToShortString() != outCode) continue;
                        bool takes = false;
                        foreach (CraftingRecipeIngredient ing in r.ResolvedIngredients)
                        {
                            if (ing != null && !ing.IsTool && ing.SatisfiesAsIngredient(s.Itemstack, false)) takes = true;
                        }
                        if (takes) { chunks += s.StackSize; break; }
                    }
                }
                if (chunks > 0) oreLeft = "; " + chunks + " chunks of its ore still in the bag (craft what=" + outCode + " without n crushes them all)";
            }
            job.Status = "crafted " + made + " " + outCode + oreLeft + "; " + CarriedText();
        }
    }
}
