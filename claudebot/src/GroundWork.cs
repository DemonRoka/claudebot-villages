using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// groundwork what=code [n=1]: a thing worked as it lies on the ground with a tool, as a player does it — Shift + right
    /// click to lay it down, then right click held with the tool (the game's CollectibleBehaviorGroundStoredProcessable:
    /// a soaked hide scraped with a knife into a scraped one, 15.10 the leather chain). The game's own handler needs a
    /// player (its hotbar, its hands), so the end of it is done here the same way: the thing becomes what remains of it,
    /// what falls off goes into the bag, the tool wears, and the result is picked up again.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly FieldInfo GroundToolDamage = typeof(CollectibleBehaviorGroundStoredProcessable).GetField("toolDamage",
            BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
        static readonly FieldInfo GroundTransferFreshness = typeof(CollectibleBehaviorGroundStoredProcessable).GetField("transferFreshness",
            BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);

        /// <summary>As the game's handler: the freshness of the thing worked carries over to what comes of it (a fish cut
        /// into pieces keeps how fresh it was, 25.10).</summary>
        void CarryFreshness(CollectibleBehaviorGroundStoredProcessable gp, ItemSlot from, ItemStack to)
        {
            if (to == null || from == null || from.Empty || GroundTransferFreshness == null) return;
            if (!(GroundTransferFreshness.GetValue(gp) is bool carry) || !carry) return;
            TransitionableProperties[] props = to.Collectible.GetTransitionableProperties(sapi.World, to, null);
            if (props == null) return;
            foreach (TransitionableProperties tp in props)
                if (tp != null && tp.Type == EnumTransitionType.Perish)
                {
                    CollectibleObject.CarryOverFreshness(sapi, from, to, tp);
                    break;
                }
        }

        /// <summary>An empty cell on firm ground near the bot to lay a thing on (and the surface it asks for), or null.</summary>
        BlockPos GroundWorkSpot(CollectibleBehaviorGroundStoredProcessable gp, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block gs = GroundStorageBlock;
            BlockPos feet = bot.ServerPos.AsBlockPos;
            BlockPos best = null;
            double bestD = double.MaxValue;
            for (int dx = -2; dx <= 2; dx++)
                for (int dz = -2; dz <= 2; dz++)
                    for (int dy = -1; dy <= 1; dy++)
                    {
                        if (dx == 0 && dz == 0) continue;       // not under its own feet
                        var cell = feet.AddCopy(dx, dy, dz);
                        double d = dx * dx + dz * dz + dy * dy * 2;
                        if (d >= bestD) continue;
                        Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
                        if (at.Id != 0 && !at.IsReplacableBy(gs)) continue;
                        if (ba.GetBlock(cell, BlockLayersAccess.Fluid).Id != 0 || ba.GetBlockEntity(cell) != null) continue;
                        BlockPos below = cell.DownCopy();
                        if (!ba.GetBlock(below).CanAttachBlockAt(ba, gs, below, BlockFacing.UP)) continue;
                        if (gp.RequiredSurfaceMaterials != null && Array.IndexOf(gp.RequiredSurfaceMaterials, ba.GetBlock(below).BlockMaterial) < 0) continue;
                        if (Occupied(cell) || WorkBlocked(cell, forPlayer) != null) continue;
                        bestD = d;
                        best = cell;
                    }
            return best;
        }

        /// <summary>The bag and both hands: a tool put away for the work's tool is no gain (25.10 Железный Брод: the pole put away
        /// for the knife read «got fishingpole-simple-wood x1»).</summary>
        Dictionary<string, int> CarriedAndHeld()
        {
            Dictionary<string, int> d = Carried();
            foreach (ItemSlot s in new[] { bot.RightHandItemSlot, bot.LeftHandItemSlot })
            {
                if (s == null || s.Empty) continue;
                int k;
                d.TryGetValue(CodeOf(s), out k);
                d[CodeOf(s)] = k + s.StackSize;
            }
            return d;
        }

        string GainedHeld(Dictionary<string, int> before)
        {
            var plus = new Dictionary<string, int>();
            foreach (var kv in CarriedAndHeld())
            {
                int was;
                before.TryGetValue(kv.Key, out was);
                if (kv.Value > was) plus[kv.Key] = kv.Value - was;
            }
            return plus.Count == 0 ? "nothing" : Summary(plus);
        }

        IEnumerable<object> GroundWorkSkill(JObject o)
        {
            string what = What(o, null);
            if (string.IsNullOrEmpty(what)) throw new TaskFail("groundwork what=<code> [n=]: what to lay down and work (a soaked hide)");
            System.Func<ItemStack, bool> named = Matcher(what);
            System.Func<ItemStack, bool> workable = st => st != null && named(st) && st.Collectible.GetBehavior<CollectibleBehaviorGroundStoredProcessable>() != null;
            int want = Math.Max(1, Math.Min(64, (int?)o["n"] ?? 1));
            string forPlayer = ForPlayer(o);
            if (!bot.RightHandItemSlot.Empty && workable(bot.RightHandItemSlot.Itemstack)) Unequip();
            if (BagFind(workable) < 0)
                throw new TaskFail(BagFind(named) >= 0 ? what + " is not worked lying on the ground" : "I have no " + what + " (" + CarriedText() + ")");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Dictionary<string, int> had = CarriedAndHeld();
            var left = new List<string>();          // what did not go into a full bag: where it lies (25.10: a pike's bones)
            int done = 0;
            for (int i = 0; i < want; i++)
            {
                int k = BagFind(workable);
                if (k < 0) break;
                var gp = bag[k].Itemstack.Collectible.GetBehavior<CollectibleBehaviorGroundStoredProcessable>();
                string code = CodeOf(bag[k]);
                // The tool first: in the hand while working, as the game asks of a player.
                System.Func<ItemStack, bool> tool = st => st != null && (!gp.Tool.HasValue || st.Collectible.Tool == gp.Tool);
                if (gp.Tool.HasValue && !(tool(bot.RightHandItemSlot.Itemstack) && !bot.RightHandItemSlot.Empty) && !Equip(tool))
                {
                    foreach (object s in Fetch(gp.Tool.Value.ToString().ToLowerInvariant())) yield return s;
                    if (!Equip(tool)) throw new TaskFail("need a " + gp.Tool.Value.ToString().ToLowerInvariant() + " to work " + code + " (" + CarriedText() + ")");
                }
                BlockPos spot = GroundWorkSpot(gp, forPlayer);
                if (spot == null) throw new TaskFail("no free firm ground within 2 m to lay " + code + " on" + (gp.RequiredSurfaceMaterials != null ? " (it wants " + string.Join("/", Array.ConvertAll(gp.RequiredSurfaceMaterials, m => m.ToString().ToLowerInvariant())) + " under it)" : ""));
                foreach (object s in ReachFor(spot)) yield return s;
                Vec3d at = new Vec3d(spot.X + 0.5, spot.Y + 0.1, spot.Z + 0.5);
                FaceTowards(at);
                // Shift + right click: on the ground.
                k = BagFind(workable);
                if (k < 0) break;
                if (ba.GetBlockEntity(spot) != null || Occupied(spot)) throw new TaskFail("the place at " + P(spot) + " got taken");
                PlayAnim("interactstatic");
                yield return 0.4;
                StopAnim("interactstatic");
                ba.SetBlock(GroundStorageBlock.BlockId, spot);
                var be = ba.GetBlockEntity(spot) as BlockEntityGroundStorage;
                if (be == null) throw new TaskFail("could not lay anything down at " + P(spot));
                be.MeshAngle = bot.ServerPos.Yaw;
                be.DetermineStorageProperties(bag[k]);
                ItemSlot slot = be.Inventory[0];
                if (bag[k].TryPutInto(sapi.World, slot, 1) <= 0)
                {
                    if (be.Inventory.Empty) ba.SetBlock(0, spot);
                    throw new TaskFail(code + " does not lie on the ground there");
                }
                bag[k].MarkDirty();
                SaveBag();
                be.DetermineStorageProperties(null);
                be.MarkDirty(true);
                WallSound(be);
                // The work itself: as long as the game's handler wants the button held.
                string anim = string.IsNullOrEmpty(gp.ProcessingAnimationCode) ? "interactstatic" : gp.ProcessingAnimationCode;
                PlayAnim(anim);
                double until = Seconds + Math.Max(0.5, gp.ProcessTime);
                double nextSound = 0;
                while (Seconds < until)
                {
                    if (ba.GetBlockEntity(spot) != be || slot.Empty) { StopAnim(anim); throw new TaskFail("someone took " + code + " from " + P(spot)); }
                    if (gp.ProcessingSound != null && Seconds >= nextSound)
                    {
                        nextSound = Seconds + 1.0;
                        sapi.World.PlaySoundAt(gp.ProcessingSound, at.X, at.Y, at.Z, null, true, 16f, 1f);
                    }
                    yield return 0.25;
                }
                StopAnim(anim);
                // What the game's OnContainedInteractStop does for a player: what falls off into the bag, the thing becomes
                // what remains of it, the tool wears by its damage.
                if (gp.ProcessedStacks != null)
                    foreach (BlockDropItemStack drop in gp.ProcessedStacks)
                    {
                        ItemStack got = drop?.GetNextItemStack(1f);
                        if (got == null) continue;
                        CarryFreshness(gp, slot, got);
                        ItemStack rest = PutInBag(got);
                        if (rest != null)
                        {
                            left.Add(CodeOf(rest) + " x" + rest.StackSize + " at " + P(spot));
                            sapi.World.SpawnItemEntity(rest, at);
                        }
                    }
                ItemStack remaining = gp.RemainingItem?.ResolvedItemstack?.Clone();
                CarryFreshness(gp, slot, remaining);
                slot.Itemstack = remaining;
                slot.MarkDirty();
                be.MarkDirty(true);
                if (gp.Tool.HasValue && !bot.RightHandItemSlot.Empty)
                {
                    int damage = GroundToolDamage == null ? 1 : Convert.ToInt32(GroundToolDamage.GetValue(gp) ?? 1);
                    bot.RightHandItemSlot.Itemstack.Collectible.DamageItem(sapi.World, bot, bot.RightHandItemSlot, Math.Max(1, damage));
                    bot.RightHandItemSlot.MarkDirty();
                    SyncGear();
                }
                sapi.World.PlaySoundAt(gp.CompletionSound ?? gp.ProcessingSound, at.X, at.Y, at.Z, null, true, 16f, 1f);
                // And back into the bag (it can go on to the next process: a scraped hide into the tannin).
                yield return 0.3;
                if (!slot.Empty)
                {
                    ItemStack rest = PutInBag(slot.TakeOutWhole());
                    if (rest != null)
                    {
                        slot.Itemstack = rest;
                        left.Add(CodeOf(rest) + " x" + rest.StackSize + " at " + P(spot));
                    }
                    slot.MarkDirty();
                }
                if (be.Inventory.Empty) ba.SetBlock(0, spot);
                else be.MarkDirty(true);
                SaveBag();
                done++;
            }
            if (done == 0) throw new TaskFail("worked nothing on the ground");
            job.Status = "worked " + done + " " + what + " on the ground; got " + GainedHeld(had)
                + (left.Count > 0 ? "; my bag is full — left lying: " + string.Join(", ", left.ToArray()) + " (make room, then pick it up)" : "")
                + "; " + CarriedText();
        }
    }
}
