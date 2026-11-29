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
    /// Stripping trees of their leaves (for seeds, which a felled crown mostly loses) and wearing backpacks.
    /// Leaves come off by hand or, faster, with shears: a shears cut takes the leaf hit and up to five more
    /// around it, one durability each, as ItemShears does for a player. The bot stands at spots around the
    /// trunk and takes what is within a player's reach from each.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double Reach = 4.5;           // a survival player's picking range
        const double PlaceReach = 9.0;      // setting blocks of a plan: twice that (the player, 10.10: the bot circled by the walls)

        /// <summary>Every block the game's tree felling would take, starting at the trunk (logs and leaves).</summary>
        List<BlockPos> TreeParts(BlockPos trunk)
        {
            var list = new List<BlockPos>();
            if (anyAxe == null) anyAxe = sapi.World.GetItem(new AssetLocation("game:axe-flint")) as ItemAxe;
            if (findTree == null) findTree = typeof(ItemAxe).GetMethod("FindTree");
            if (anyAxe == null || findTree == null) return list;
            object[] args = { sapi.World, trunk, 0, 0 };
            var parts = findTree.Invoke(anyAxe, args) as System.Collections.IEnumerable;
            if (parts == null) return list;
            foreach (object p in parts)
            {
                var bp = p as BlockPos;
                if (bp != null) list.Add(bp.Copy());
            }
            return list;
        }

        static bool IsLeaves(Block b) => b != null && b.Id != 0 && b.BlockMaterial == EnumBlockMaterial.Leaves;

        Vec3d EyeAt(Vec3d feet) => feet.AddCopy(0, bot.LocalEyePos.Y, 0);

        static Vec3d MidOf(BlockPos p) => new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);

        /// <summary>Places to stand around a trunk, walking round it: two rings, on the ground of each column.</summary>
        List<Vec3d> SpotsAround(BlockPos trunk)
        {
            var spots = new List<Vec3d>();
            foreach (double radius in new[] { 2.0, 3.5 })
            {
                for (int k = 0; k < 8; k++)
                {
                    double a = k * Math.PI / 4;
                    int x = (int)Math.Floor(trunk.X + 0.5 + Math.Sin(a) * radius), z = (int)Math.Floor(trunk.Z + 0.5 + Math.Cos(a) * radius);
                    int gy;
                    char ch = Classify(x, z, out gy);
                    if (gy <= 0 || ch == '~' || ch == 'T' || Math.Abs(gy + 1 - trunk.Y) > 3) continue;
                    var feet = new BlockPos(x, gy + 1, z, 0);
                    if (!Standable(feet)) continue;
                    spots.Add(Center(feet));
                }
            }
            return spots;
        }

        /// <summary>A shears cut: the leaf hit and up to five more leaves one block around it.</summary>
        int ShearCut(BlockPos hit, ItemSlot shears, System.Func<BlockPos, bool> allowed = null)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int n = 0;
            if (IsLeaves(ba.GetBlock(hit)) && (allowed == null || allowed(hit))) { ba.BreakBlock(hit, null); n++; }
            var around = new List<BlockPos>();
            for (int dx = -1; dx <= 1; dx++)
            {
                for (int dy = -1; dy <= 1; dy++)
                {
                    for (int dz = -1; dz <= 1; dz++)
                    {
                        if (dx == 0 && dy == 0 && dz == 0) continue;
                        BlockPos p = hit.AddCopy(dx, dy, dz);
                        if (IsLeaves(ba.GetBlock(p)) && (allowed == null || allowed(p))) around.Add(p);
                    }
                }
            }
            around.Sort((a, b) => (Sq(a.X - hit.X) + Sq(a.Y - hit.Y) + Sq(a.Z - hit.Z)).CompareTo(Sq(b.X - hit.X) + Sq(b.Y - hit.Y) + Sq(b.Z - hit.Z)));
            int extra = 0;
            foreach (BlockPos p in around)
            {
                if (extra >= 5 || shears.Empty) break;
                ba.BreakBlock(p, null);
                extra++;
                n++;
                shears.Itemstack.Collectible.DamageItem(sapi.World, bot, shears);
            }
            shears.MarkDirty();
            SyncGear();
            if (n > 0) SettleSoon(hit);                  // snow that lay on the cut leaves comes down (Loose.cs)
            return n;
        }

        IEnumerable<object> StripSkill(JObject o, JObject forest = null)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int r = (int?)o["r"] ?? 16;
            // Explicit x/z can refer to an unloaded grove: TargetOf then has no height map and returns y=1.
            // Load the search area before finding trunks, then resolve the standing height again.
            int cx = (int)Math.Floor(center.X), cz = (int)Math.Floor(center.Z);
            for (int i = 0; i < 40 && LoadArea(cx - r, cz - r, cx + r, cz + r) > 0; i++) yield return 0.25;
            if (LoadArea(cx - r, cz - r, cx + r, cz + r) > 0)
                throw new TaskFail("forest area is still loading; try this grove again shortly");
            if (o["x"] != null && o["z"] != null && o["y"] == null && o["pos"] == null && o["player"] == null)
                center = TargetOf(o);
            string woodKind = (string)o["wood"];
            int maxTrees = (int?)o["trees"] ?? 1000;
            string forPlayer = ForPlayer(o);
            System.Func<ItemStack, bool> seeds = Matcher("treeseed"), sticks = Matcher("stick");
            int seeds0 = CountCarried(seeds), sticks0 = CountCarried(sticks);
            // Shears if there are any (bag, ground, chests nearby), else bare hands; the left hand keeps its torch.
            bool shears = Equip(Matcher("shears"));
            if (!shears)
            {
                bool found = true;
                IEnumerator<object> f = FetchTo("shears", false, 16).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!f.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        found = false;
                        break;
                    }
                    yield return f.Current;
                }
                shears = found && Equip(Matcher("shears"));
                if (!shears) Unequip();
            }
            var skip = new HashSet<long>();
            int trees = 0, cut = 0, inspected = 0;
            // Bound unproductive inspection as well as productive harvesting.
            int maxInspected = Math.Min(128, Math.Max(16, maxTrees * 8));
            while (trees < maxTrees && inspected < maxInspected)
            {
                BlockPos trunk = forest != null ? (inspected == 0 ? ForestPos(forest) : null) : FindTreeBase(center, r, woodKind, skip);
                if (trunk == null) break;
                skip.Add(Key(trunk));
                inspected++;
                if (WorkBlocked(trunk, forPlayer) != null) continue;
                var leaves = new List<BlockPos>();
                foreach (BlockPos p in TreeParts(trunk)) if (IsLeaves(ba.GetBlock(p))) leaves.Add(p);
                if (leaves.Count == 0) continue;
                int cutBefore = cut;
                Progress("stripping the tree at " + P(trunk) + ": " + leaves.Count + " leaves");
                foreach (Vec3d spot in SpotsAround(trunk))
                {
                    bool any = false;
                    foreach (BlockPos l in leaves)
                    {
                        if (IsLeaves(ba.GetBlock(l)) && EyeAt(spot).DistanceTo(MidOf(l)) <= Reach) { any = true; break; }
                    }
                    if (!any) continue;
                    bool reached = true;
                    IEnumerator<object> walk = WalkTo(spot, 0.6).GetEnumerator();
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
                    if (!reached) continue;
                    for (int guard = 0; guard < 80; guard++)
                    {
                        Vec3d eye = EyeAt(bot.ServerPos.XYZ);
                        BlockPos hit = null;
                        double best = Reach;
                        foreach (BlockPos l in leaves)
                        {
                            if (!IsLeaves(ba.GetBlock(l)) || WorkBlocked(l, forPlayer) != null || !CanHit(l)) continue;
                            double d = eye.DistanceTo(MidOf(l));
                            if (d <= best) { best = d; hit = l; }
                        }
                        if (hit == null) break;
                        if (forest != null) ForestRoom();
                        FaceTowards(MidOf(hit));
                        ItemSlot hand = bot.RightHandItemSlot;
                        bool withShears = shears && !hand.Empty && hand.Itemstack.Collectible.Tool == EnumTool.Shears;
                        try
                        {
                            bot.ServerControls.LeftMouseDown = true;
                            yield return withShears ? 0.4 : 0.55;
                            // the one break guard (BreakGuard.cs): a claim, a hedge in someone's building
                            if (!IsLeaves(ba.GetBlock(hit)) || (WorkBlocked(hit, forPlayer) ?? BreakRefusal(hit, BreakWhy.Work, forPlayer)) != null || !CanHit(hit)) continue;
                            cut += withShears ? ShearCut(hit, hand, p => leaves.Exists(l => l.Equals(p)) && WorkBlocked(p, forPlayer) == null && BreakRefusal(p, BreakWhy.Work, forPlayer) == null && CanHit(p)) : BreakLeaf(hit);
                            if (forest != null) { forest["leavesCut"] = ((int?)forest["leavesBefore"] ?? 0) + cut; SaveForest(forest); }
                        }
                        finally
                        {
                            if (bot != null) bot.ServerControls.LeftMouseDown = false;
                        }
                        if (shears && (hand.Empty || hand.Itemstack.Collectible.Tool != EnumTool.Shears))
                        {
                            shears = Equip(Matcher("shears"));          // spare shears in the bag, or on by hand
                            if (!shears) Progress("the shears broke, going on by hand");
                        }
                        yield return 0.1;
                    }
                }
                // A high or inaccessible crown does not consume the work quota.
                if (cut == cutBefore) continue;
                trees++;
                // Seeds and sticks fell around the tree: pick them up.
                if (forest != null) continue; // The durable tree job collects its complete drop set.
                yield return 1.0;
                foreach (EntityItem ei in GroundItems(Center(trunk), 7, st => seeds(st) || sticks(st)))
                {
                    if (ei.ServerPos.Y > bot.ServerPos.Y + 2.5) continue;
                    bool stop = false;
                    IEnumerator<object> pick = PickUp(ei).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!pick.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            stop = f.Message.StartsWith("my bag is full");
                            break;
                        }
                        yield return pick.Current;
                    }
                    if (stop) break;
                }
                Progress("stripped " + trees + " trees, " + cut + " leaves; seeds +" + (CountCarried(seeds) - seeds0));
            }
            // No tree here at all: said so, and where trees are found (16.11 «Проба» e158: Ярополк's «палки» by the village's
            // fire, «no reachable leaves among 0 inspected trees within 16 m» three times in an hour).
            if (trees == 0 && inspected == 0)
                throw new TaskFail("no reachable " + (woodKind ?? "") + " leaves: no tree within " + r + " m of " + P(center)
                    + " — find tree (it looks up to 512 m), go to the nearest, and strip there");
            if (trees == 0) throw new TaskFail("no reachable " + (woodKind ?? "") + " leaves among " + inspected + " inspected trees within " + r + " m of " + P(center));
            job.Status = "stripped " + trees + " " + (woodKind ?? "") + " trees of " + cut + " leaves (higher ones out of reach stay); seeds +"
                + (CountCarried(seeds) - seeds0) + ", sticks +" + (CountCarried(sticks) - sticks0) + "; " + CarriedText();
        }

        int BreakLeaf(BlockPos p)
        {
            if (!IsLeaves(sapi.World.BlockAccessor.GetBlock(p))) return 0;
            sapi.World.BlockAccessor.BreakBlock(p, null);
            return 1;
        }

        // ---- backpacks ----

        static int BagSlotsOf(ItemStack st)
        {
            if (st == null || st.ItemAttributes == null) return 0;
            JsonObject b = st.ItemAttributes["backpack"];
            return b.Exists ? b["quantitySlots"].AsInt(0) : 0;
        }

        static bool IsBackpack(ItemStack st) => BagSlotsOf(st) > 0;

        /// <summary>The bag: as many places as a player's hotbar and pockets give (16), plus the backpacks worn.</summary>
        int BagCapacity()
        {
            int cap = BagSize;
            IInventory gear = GearInventory();
            if (gear == null) return cap;
            for (int i = 17; i < gear.Count && i <= 18; i++) cap += BagSlotsOf(gear[i].Itemstack);
            if (packs != null) for (int i = 0; i < packs.Count; i++) cap += BagSlotsOf(packs[i].Itemstack);
            return cap;
        }

        void ResizeBag()
        {
            int cap = BagCapacity();
            if (bag != null && bag.Count == cap) return;
            var nb = new InventoryGeneric(cap, "claudebot-bag", bot.EntityId.ToString(), sapi);
            if (bag != null)
            {
                int j = 0;
                for (int i = 0; i < bag.Count; i++)
                {
                    if (bag[i].Empty) continue;
                    if (j < cap) nb[j++].Itemstack = bag[i].Itemstack;
                    else sapi.World.SpawnItemEntity(bag[i].Itemstack, bot.ServerPos.XYZ.Add(0, 0.5, 0));   // no room any more
                }
            }
            bag = nb;
            SaveBag();
        }

        /// <summary>The four places for bags, as the panel numbers them (slot=): 0-1 the gear's (17-18), 2-3 the packs.</summary>
        ItemSlot[] BagHolders()
        {
            IInventory gear = GearInventory();
            var res = new ItemSlot[4];
            for (int i = 0; i < 2; i++) if (gear != null && 17 + i < gear.Count) res[i] = gear[17 + i];
            for (int i = 0; i < 2; i++) if (packs != null && i < packs.Count) res[2 + i] = packs[i];
            return res;
        }

        ItemSlot FreeHolder()
        {
            foreach (ItemSlot s in BagHolders()) if (s != null && s.Empty) return s;
            return null;
        }

        int UsedPlaces()
        {
            int n = 0;
            for (int i = 0; i < bag.Count; i++) if (!bag[i].Empty) n++;
            return n;
        }

        /// <summary>For the answers: «on my back: basket-normal-reed 3 (slot=0), hunterbackpack 4 (slot=2); 2 of 4 places for
        /// bags free; the bag has 23 places, 12 taken».</summary>
        string WornText()
        {
            var on = new List<string>();
            int free = 0;
            ItemSlot[] h = BagHolders();
            for (int i = 0; i < h.Length; i++)
            {
                if (h[i] == null) continue;
                if (h[i].Empty) { free++; continue; }
                on.Add(CodeOf(h[i]) + " " + BagSlotsOf(h[i].Itemstack) + " (slot=" + i + ")");
            }
            return "on my back: " + (on.Count == 0 ? "no bags" : string.Join(", ", on.ToArray())) + "; " + free + " of 4 places for bags free; the bag has "
                + BagCapacity() + " places, " + UsedPlaces() + " taken";
        }

        /// <summary>The bag lying in the bag with the most places that matches (-1: none): the best one goes on first.</summary>
        int BagFindBiggest(System.Func<ItemStack, bool> match)
        {
            int best = -1;
            for (int i = 0; i < bag.Count; i++)
                if (!bag[i].Empty && match(bag[i].Itemstack) && (best < 0 || BagSlotsOf(bag[i].Itemstack) > BagSlotsOf(bag[best].Itemstack))) best = i;
            return best;
        }

        /// <summary>What a bag holds in its own stack (a player's full backpack given to the bot: CollectibleBehaviorHeldBag
        /// keeps it in the attributes backpack/slots), taken out of it.</summary>
        ItemStack[] TakeContents(ItemStack bagStack)
        {
            var res = new List<ItemStack>();
            foreach (ItemStack st in BagContents(bagStack)) if (st != null && st.StackSize > 0) res.Add(st);
            if (res.Count > 0) bagStack.Attributes.RemoveAttribute("backpack");
            return res.ToArray();
        }

        int CountContents(ItemStack bagStack)
        {
            int n = 0;
            foreach (ItemStack st in BagContents(bagStack)) if (st != null && st.StackSize > 0) n++;
            return n;
        }

        /// <summary>
        /// The worn bag to take off for one of `places` places: swap=&lt;code&gt; names it, swap=1 — the smallest worn.
        /// Only a smaller one, unless it is named (a player may ask for any swap) and this is the first of the order.
        /// </summary>
        ItemSlot HolderToReplace(string replace, int places, bool mustGain)
        {
            bool any = replace == "" || replace == "1" || replace == "true" || replace == "smallest";
            System.Func<ItemStack, bool> named = any ? (System.Func<ItemStack, bool>)(st => true) : Matcher(replace);
            ItemSlot pick = null;
            foreach (ItemSlot s in BagHolders())
            {
                if (s == null || s.Empty || !named(s.Itemstack)) continue;
                if (pick == null || BagSlotsOf(s.Itemstack) < BagSlotsOf(pick.Itemstack)) pick = s;
            }
            if (pick == null) throw new TaskFail("wearing no " + replace + " to take off; " + WornText());
            if ((any || mustGain) && BagSlotsOf(pick.Itemstack) >= places)
                throw new TaskFail("the smallest bag on my back, " + CodeOf(pick) + ", has " + BagSlotsOf(pick.Itemstack) + " places, the new one "
                    + places + ": a change gains nothing (" + WornText()
                    + "); swap=<code> takes that one off anyway");
            return pick;
        }

        /// <summary>
        /// wear [what=backpack] [n=4] [swap=&lt;code&gt;|1]: bags put on as a player puts them on its back — into a free one
        /// of the four places for bags, from the bag (the biggest first), else from the ground or a chest near. What a bag
        /// holds in its own stack (a player's full backpack) comes out into the bag, as a player's inventory shows it once
        /// worn. With every place taken swap= changes them, as a player swaps a bag on its back for one in the cursor: the worn
        /// one named (1: the smallest) comes off into the bag, the new one goes on in its place — n=1 then by default, and only
        /// when what is in the bag fits the places it has after (22.10: residents change bags for better ones).
        /// </summary>
        IEnumerable<object> WearSkill(JObject o)
        {
            string what = What(o, "backpack");
            System.Func<ItemStack, bool> named = Matcher(what);
            System.Func<ItemStack, bool> match = st => named(st) && IsBackpack(st);
            string replace = o["swap"] == null ? null : ((string)o["swap"] ?? "").Trim().ToLowerInvariant();
            int want = (int?)o["n"] ?? (replace != null ? 1 : 4);
            int worn = 0, unpacked = 0;
            var offs = new List<string>();
            string why = null;
            for (int k = 0; k < want; k++)
            {
                ItemSlot free = FreeHolder();
                if (free == null && replace == null)
                {
                    if (worn == 0) why = "all four places for bags are taken (" + WornText() + "): wear what=" + what
                        + " swap=<the one to take off> (swap=1 — the smallest), or unwear first";
                    break;
                }
                if (BagFindBiggest(match) < 0)
                {
                    bool found = true;
                    IEnumerator<object> f = FetchTo(what, false, 16).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!f.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            found = false;
                            break;
                        }
                        yield return f.Current;
                    }
                    // Even when the walk failed it may have been picked up on the way: look in the bag again.
                    if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) Unequip();
                }
                int bi = BagFindBiggest(match);
                if (bi < 0) break;
                ItemStack fresh = bag[bi].Itemstack;
                ItemSlot old = null;
                if (free == null)
                {
                    if (k == 0) old = HolderToReplace(replace, BagSlotsOf(fresh), false);
                    else
                    {
                        try { old = HolderToReplace(replace, BagSlotsOf(fresh), true); }
                        catch (TaskFail) { break; }         // nothing more to gain: the ones changed stay
                    }
                    int after = BagCapacity() - BagSlotsOf(old.Itemstack) + BagSlotsOf(fresh);
                    int usedAfter = UsedPlaces() - (bag[bi].StackSize <= 1 ? 1 : 0) + 1 + CountContents(fresh);
                    if (usedAfter > after)
                    {
                        string full = "taking off " + CodeOf(old) + " (" + BagSlotsOf(old.Itemstack) + " places) for " + CodeOf(fresh) + " ("
                            + BagSlotsOf(fresh) + ") leaves " + after + " places for " + usedAfter + " things: free " + (usedAfter - after)
                            + " places first (store what=… or give — the body's orders; the skill storeall puts all away)";
                        if (k == 0) throw new TaskFail(full + "; " + WornText());
                        why = full;
                        break;
                    }
                }
                PlayAnim("interactstatic");
                yield return 0.6;
                StopAnim("interactstatic");
                if (!ReferenceEquals(bag[bi].Itemstack, fresh))
                {
                    bi = -1;
                    for (int i = 0; i < bag.Count && bi < 0; i++) if (ReferenceEquals(bag[i].Itemstack, fresh)) bi = i;
                    if (bi < 0) break;
                }
                ItemSlot place = old ?? free;
                if (!place.Empty && old == null) break;     // taken meanwhile
                ItemStack on = bag[bi].TakeOut(1);
                bag[bi].MarkDirty();
                ItemStack[] inside = TakeContents(on);
                ItemStack off = place.Itemstack;
                if (off != null) offs.Add(CodeOf(off));
                place.Itemstack = on;
                place.MarkDirty();
                worn++;
                ResizeBag();
                if (off != null)
                {
                    ItemStack left = PutInBag(off);
                    if (left != null) sapi.World.SpawnItemEntity(left, bot.ServerPos.XYZ.Add(0, 0.5, 0));     // checked above: it fits
                }
                foreach (ItemStack st in inside)
                {
                    ItemStack left = PutInBag(st);
                    if (left != null) sapi.World.SpawnItemEntity(left, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                    unpacked++;
                }
                SaveBag();
                SyncGear();
            }
            if (worn == 0)
            {
                // The ones asked for may already be on the back (17.11 e183: five residents asked for «backpack-sturdy» they
                // wore): say that plainly, not «found no … to put on».
                int onBack = 0;
                foreach (ItemSlot h in BagHolders())
                    if (h != null && !h.Empty && match(h.Itemstack)) onBack++;
                if (onBack > 0 && !(why != null && why.StartsWith("taking off")))
                    throw new TaskFail("no " + what + " lying loose to put on: " + onBack + " of that kind are already on my back, nothing more of it in my bag, on the ground or in a chest near; " + WornText()
                        + "; it needs no wear (swap=<code> only to change a worn bag for another one)");
                throw new TaskFail(why ?? ("found no " + what + " to put on: none in my bag, on the ground or in a chest near; " + WornText()));
            }
            job.Status = "put on " + worn + " " + what + (offs.Count > 0 ? "; took off " + string.Join(", ", offs.ToArray()) + " (it lies in my bag)" : "")
                + (unpacked > 0 ? "; " + unpacked + " stacks that were inside it are in my bag" : "") + "; " + WornText()
                + (why != null ? "; stopped: " + why : "");
        }

        static bool HasStack(List<ItemStack> list, ItemStack st)
        {
            foreach (ItemStack x in list) if (ReferenceEquals(x, st)) return true;
            return false;
        }

        /// <summary>
        /// unwear [what=&lt;code&gt; | slot=0-3] [store=0] [pos= | x= y= z=]: a worn bag taken off its back, as a player takes it
        /// off (22.10). Its places go with it: what is in the bag must fit the places left, and the bag itself takes
        /// one of them. When it would not, the stacks over go into a store first — the nearest within 16 m with room (pos= for
        /// another; tools, food and bags last) — as a player empties a backpack's places into a chest before it takes it off;
        /// store=0: refuse instead. Without what= and slot=, the smallest worn. The bag taken off lies in the bag.
        /// </summary>
        IEnumerable<object> UnwearSkill(JObject o)
        {
            ItemSlot[] h = BagHolders();
            ItemSlot off = null;
            string what = (string)o["what"];
            if (o["slot"] != null)
            {
                int i = (int)o["slot"];
                if (i < 0 || i >= h.Length || h[i] == null) throw new TaskFail("slot=" + i + ": the places for bags are slot=0-3; " + WornText());
                off = h[i];
                if (off.Empty) throw new TaskFail("slot=" + i + " has no bag on; " + WornText());
            }
            else
            {
                System.Func<ItemStack, bool> named = string.IsNullOrEmpty(what) || what == "all" ? (System.Func<ItemStack, bool>)(st => true) : Matcher(what);
                foreach (ItemSlot s in h)
                    if (s != null && !s.Empty && named(s.Itemstack) && (off == null || BagSlotsOf(s.Itemstack) < BagSlotsOf(off.Itemstack))) off = s;
                if (off == null) throw new TaskFail("wearing no " + (what ?? "bag") + "; " + WornText());
            }
            string code = CodeOf(off);
            int places = BagSlotsOf(off.Itemstack);
            CompactBag();
            int after = BagCapacity() - places;
            int over = UsedPlaces() + 1 - after;
            var stored = new List<string>();
            if (over > 0)
            {
                string why = "taking off " + code + " (" + places + " places) leaves " + after + " places for " + (UsedPlaces() + 1)
                    + " things (the bag itself goes in too)";
                string no = ((string)o["store"] ?? "").ToLowerInvariant();
                if (no == "0" || no == "false" || no == "no")
                    throw new TaskFail(why + ": free " + over + " places first (store what=… or give; the skill storeall puts all away), or unwear without store=0 — it puts them into a chest near");
                var away = new List<ItemStack>();
                for (int pass = 0; pass < 2 && away.Count < over; pass++)
                    for (int i = bag.Count - 1; i >= 0 && away.Count < over; i--)
                    {
                        if (bag[i].Empty || HasStack(away, bag[i].Itemstack)) continue;
                        ItemStack st = bag[i].Itemstack;
                        bool keep = st.Collectible.NutritionProps != null || st.Collectible.GetTool(new DummySlot(st)).HasValue || IsBackpack(st);
                        if (pass == 0 && keep) continue;
                        away.Add(st);
                    }
                foreach (ItemStack st in away)
                {
                    ItemStack one = st;
                    System.Func<ItemStack, bool> it = x => ReferenceEquals(x, one);
                    if (BagFind(it) < 0) continue;              // merged into another stack meanwhile
                    BlockPos chest = null;
                    string none = null;
                    if (o["pos"] != null || o["x"] != null) chest = ContainerArg(o, null);
                    else
                    {
                        try { chest = StoreTarget(it); }
                        catch (TaskFail e) { none = e.Message; }
                    }
                    if (chest == null)
                        throw new TaskFail(why + (stored.Count > 0 ? "; put away " + string.Join("; ", stored.ToArray()) : "") + "; then " + none
                            + ": give or drop " + (UsedPlaces() + 1 - after) + " things, then unwear again");
                    if (Locked(chest)) throw new TaskFail(why + "; the container at " + P(chest) + " is locked");
                    string label = st.StackSize + "x " + CodeOf(st);
                    foreach (object s in PutInto(chest, it, st.StackSize)) yield return s;
                    stored.Add(label + " into " + P(chest));
                }
                CompactBag();
                over = UsedPlaces() + 1 - after;
                if (over > 0)
                    throw new TaskFail(why + "; after putting away " + string.Join("; ", stored.ToArray()) + " still " + over
                        + " too many: store, give or drop them, then unwear again");
            }
            PlayAnim("interactstatic");
            yield return 0.6;
            StopAnim("interactstatic");
            if (off.Empty || CodeOf(off) != code) throw new TaskFail("the " + code + " is not on my back any more; " + WornText());
            if (UsedPlaces() + 1 > BagCapacity() - places)
                throw new TaskFail("my bag filled up meanwhile: " + code + " stays on; " + WornText());
            ItemStack bagStack = off.Itemstack;
            off.Itemstack = null;
            off.MarkDirty();
            ResizeBag();
            ItemStack rest = PutInBag(bagStack);
            if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));       // checked above: it fits
            SaveBag();
            SyncGear();
            job.Status = "took off " + code + " (" + places + " places); it lies in my bag"
                + (stored.Count > 0 ? "; put away first: " + string.Join("; ", stored.ToArray()) : "") + "; " + WornText();
        }
    }
}
