using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        /// <summary>
        /// A bowl or pot of food gone to rot (the game shows «Rotten Food»), or a bucket with rot in it (milk left in it
        /// spoils to rot, which cannot be poured out — rot has no «whenSpilled»): nobody eats it, water empties it. The
        /// contents are brought up to date first, as the game does for a player's inventory (UpdateAndGetTransitionStates
        /// turns a meal with a rotten part into rot altogether).
        /// </summary>
        bool RottenFood(ItemSlot slot)
        {
            if (slot == null || slot.Empty) return false;
            Block b = slot.Itemstack.Block;
            if (!(b is BlockMeal || b is BlockCookedContainer || b is BlockLiquidContainerBase) || b is BlockPie) return false;
            try { slot.Itemstack.Collectible.UpdateAndGetTransitionStates(sapi.World, slot); }
            catch (Exception) { }
            ItemStack[] contents = ((BlockContainer)b).GetNonEmptyContents(sapi.World, slot.Itemstack);
            return contents != null && contents.Length > 0 && MealMeshCache.ContentsRotten(contents);
        }

        List<ItemSlot> CarriedSlots()
        {
            var list = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            for (int i = 0; i < bag.Count; i++) list.Add(bag[i]);
            return list;
        }

        int CountRotten(System.Func<ItemStack, bool> named)
        {
            int n = 0;
            foreach (ItemSlot s in CarriedSlots())
            {
                if (!s.Empty && (named == null || named(s.Itemstack)) && RottenFood(s)) n += s.StackSize;
            }
            return n;
        }

        /// <summary>Not emptied yet: still a meal or a pot (an emptied one is a bare bowl), or a bucket with rot in it.</summary>
        bool FullMealOrPot(ItemStack st)
        {
            if (st == null) return false;
            if (st.Block is BlockMeal || st.Block is BlockCookedContainer) return true;
            var lc = st.Block as BlockLiquidContainerBase;
            if (lc == null) return false;
            ItemStack[] c = lc.GetNonEmptyContents(sapi.World, st);
            return c != null && c.Length > 0 && MealMeshCache.ContentsRotten(c);
        }

        /// <summary>
        /// A container standing on the ground (a bucket at the base with milk gone to rot) taken up as a player's right
        /// click takes it, with what is inside (BlockBehaviorRightClickPickup: OnPickBlock keeps the contents, the block
        /// goes away). 13.10: «бери те, что с гнилью, но разберись, как их отмыть»; Аве: «как отмыть, в моих
        /// командах нет».
        /// </summary>
        IEnumerable<object> LiftPlaced(BlockPos pos, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(pos);
            if (!(b is BlockContainer) || !b.HasBehavior<BlockBehaviorRightClickPickup>())
                throw new TaskFail("nothing to lift by hand at " + P(pos) + " (" + b.Code.ToShortString() + ")");
            string why = UseBlocked(pos, forPlayer);
            if (why != null) throw new TaskFail(why);
            foreach (object step in ReachToUse(pos)) yield return step;
            ItemStack st = b.OnPickBlock(sapi.World, pos);
            if (st == null) throw new TaskFail("could not lift the " + b.Code.ToShortString() + " at " + P(pos));
            bool room = false;
            for (int i = 0; i < bag.Count && !room; i++) room = bag[i].Empty;
            if (!room) throw new TaskFail("my bag is full: no place for the " + CodeOf(st) + " at " + P(pos) + " (" + CarriedText() + ")");
            FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5));
            PlayAnim("interactstatic");
            try { yield return 0.4; }
            finally { StopAnim("interactstatic"); }
            if (ba.GetBlock(pos).Id != b.Id) throw new TaskFail("the " + b.Code.ToShortString() + " at " + P(pos) + " was gone");
            ItemStack rest = PutInBag(st);
            if (rest != null) throw new TaskFail("my bag is full: no place for the " + CodeOf(st) + " (" + CarriedText() + ")");
            ba.SetBlock(0, pos);
            ba.TriggerNeighbourBlockUpdate(pos);
            sapi.World.PlaySoundAt(CollectSound, bot, null, true, 16, 0.6f);
            SaveBag();
            SyncGear();
            Progress("took up the " + CodeOf(st) + " at " + P(pos));
        }

        static BlockPos SpotArg(JToken t)
        {
            if (t is JArray a && a.Count >= 3) return new BlockPos((int)a[0], (int)a[1], (int)a[2], 0);
            string[] v = ((string)t ?? "").Split(new[] { ',', ' ' }, StringSplitOptions.RemoveEmptyEntries);
            int x, y, z;
            return v.Length >= 3 && int.TryParse(v[0], out x) && int.TryParse(v[1], out y) && int.TryParse(v[2], out z) ? new BlockPos(x, y, z, 0) : null;
        }

        /// <summary>
        /// rinse: rotten food out of the bowls and pots in the bag, as a player cleans them: thrown into fresh water, a
        /// bowl or pot empties itself (BlockMeal / BlockCookedContainer.OnGroundIdle: the rot floats out, the empty one
        /// stays) and is picked up again. The game runs that only for things near a player; with nobody near, the mod
        /// gives the thrown ones that same game call itself, as it walks the bot when nobody is near. The rot is picked
        /// up too: it makes compost and black soil.
        /// </summary>
        IEnumerable<object> RinseSkill(JObject o)
        {
            string what = (string)o["what"];
            System.Func<ItemStack, bool> named = what == null ? null : Matcher(what);
            // from=x,y,z: a container standing there (a bucket) taken up first, with its rot.
            if (o["from"] != null)
            {
                BlockPos from = SpotArg(o["from"]);
                if (from == null) throw new TaskFail("from=x,y,z: where the container stands");
                foreach (object step in LiftPlaced(from, ForPlayer(o))) yield return step;
            }
            if (CountRotten(named) == 0)
            {
                job.Status = "nothing rotten to rinse" + (what != null ? " like " + what : "") + " (" + CarriedText() + ")";
                yield break;
            }
            var source = new BlockPos[1];
            foreach (object step in ReachFreshWater(o, source, 32)) yield return step;
            BlockPos water = source[0];
            var into = new Vec3d(water.X + 0.5, water.Y + 0.4, water.Z + 0.5);
            FaceTowards(into);
            PlayAnim("interactstatic");
            try { yield return 0.5; }
            finally { StopAnim("interactstatic"); }
            // One by one: an emptied stack becomes a single bowl (OnGroundIdle sets a stack of 1).
            var thrown = new List<EntityItem>();
            foreach (ItemSlot s in CarriedSlots())
            {
                while (thrown.Count < 32 && !s.Empty && (named == null || named(s.Itemstack)) && RottenFood(s))
                {
                    ItemStack one = s.TakeOut(1);
                    s.MarkDirty();
                    var ei = sapi.World.SpawnItemEntity(one, into, new Vec3d(0, 0, 0)) as EntityItem;
                    if (ei == null)
                    {
                        ItemStack back = PutInBag(one);
                        if (back != null) sapi.World.SpawnItemEntity(back, bot.ServerPos.XYZ.AddCopy(0, 0.5, 0));
                        break;
                    }
                    ei.WatchedAttributes.SetString("byPlayerUid", "claudebot");
                    noCollect[ei.EntityId] = Seconds + 300;
                    thrown.Add(ei);
                }
            }
            SaveBag();
            SyncGear();
            if (thrown.Count == 0) throw new TaskFail("could not throw anything into the water at " + P(water));
            sapi.World.PlaySoundAt(ThrowSound, bot, null, true, 16, 0.4f);
            Progress("threw " + thrown.Count + " rotten into the water at " + P(water) + "; waiting for them to empty");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            double until = Seconds + 45;
            while (Seconds < until)
            {
                bool left = false;
                foreach (EntityItem ei in thrown)
                {
                    if (!ei.Alive || !FullMealOrPot(ei.Itemstack)) continue;
                    left = true;
                    if (ei.IsTracked != 0) continue;            // a player near: the game ticks it itself
                    if (!ei.Swimming && ba.GetBlock(ei.ServerPos.AsBlockPos, BlockLayersAccess.Fluid).IsLiquid())
                    {
                        ei.Swimming = true;
                        ei.FeetInLiquid = true;
                    }
                    for (int k = 0; k < 6 && ei.Alive && FullMealOrPot(ei.Itemstack); k++) ei.Itemstack.Collectible.OnGroundIdle(ei);
                }
                if (!left) break;
                yield return 0.2;
            }
            yield return 0.3;                                   // the last rot spawned by the game's own tick
            // Back out of the water: the bowls, and the rot too — it is kept for compost and black soil (12.10:
            // «гниль нужна для крафта чернозёма, её тоже можно хранить»), not left floating.
            var got = new Dictionary<string, int>();
            int still = 0, lost = 0;
            var toTake = new List<EntityItem>();
            foreach (EntityItem ei in thrown) if (ei.Alive && ei.Itemstack != null) toTake.Add(ei);
            foreach (EntityItem r in GroundItems(into, 4, st => st.Collectible?.Code?.Path == "rot")) if (!toTake.Contains(r)) toTake.Add(r);
            foreach (EntityItem ei in toTake)
            {
                if (!ei.Alive || ei.Itemstack == null) continue;
                bool bowl = thrown.Contains(ei);
                if (bowl && FullMealOrPot(ei.Itemstack)) still++;
                string code = CodeOf(ei.Itemstack) ?? "?";
                int n = ei.Itemstack.StackSize;
                noCollect.Remove(ei.EntityId);
                if (ei.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 3.0)
                {
                    bool fail = false;
                    var walk = PickUp(ei).GetEnumerator();       // floated off: after it
                    while (true)
                    {
                        object step;
                        try
                        {
                            if (!walk.MoveNext()) break;
                            step = walk.Current;
                        }
                        catch (TaskFail)
                        {
                            fail = true;
                            break;
                        }
                        yield return step;
                    }
                    if (fail)
                    {
                        if (bowl) throw new TaskFail("my bag is full; the bowls lie in the water at " + P(water) + " (" + CarriedText() + ")");
                        lost += n;
                        continue;
                    }
                }
                else
                {
                    FaceTowards(ei.ServerPos.XYZ);
                    ItemStack st = ei.Itemstack.Clone();
                    // A bucket emptied of its rot fills from the water it lies in (the game's OnGroundIdle, 3 % a tick): that
                    // water goes back where it came from, as a player pours it out — the bucket is wanted empty.
                    var lc = st.Block as BlockLiquidContainerBase;
                    ItemStack held = bowl && lc != null ? lc.GetContent(st) : null;
                    if (held != null && held.Collectible.Code.Path.StartsWith("water")) lc.SetContent(st, null);
                    ItemStack rest = PutInBag(st);
                    if (rest != null && rest.StackSize == st.StackSize)
                    {
                        if (bowl) throw new TaskFail("my bag is full; the bowls lie in the water at " + P(water) + " (" + CarriedText() + ")");
                        lost += n;
                        continue;
                    }
                    if (rest == null) ei.Die(EnumDespawnReason.PickedUp);
                    else
                    {
                        lost += rest.StackSize;
                        n -= rest.StackSize;
                        ei.Itemstack = rest;
                        ei.WatchedAttributes.MarkPathDirty("itemstack");
                    }
                    sapi.World.PlaySoundAt(CollectSound, bot, null, true, 16, 0.6f);
                    yield return 0.25;
                }
                int c;
                got.TryGetValue(code, out c);
                got[code] = c + n;
            }
            SaveBag();
            SyncGear();
            int clean = thrown.Count - still;
            job.Status = "rinsed " + clean + " of " + thrown.Count + " in the water at " + P(water) + ": got back " + Summary(got)
                + (still > 0 ? "; " + still + " not emptied yet" : "") + (lost > 0 ? "; " + lost + " rot left in the water (bag full)" : "")
                + "; " + CarriedText();
        }
    }
}
