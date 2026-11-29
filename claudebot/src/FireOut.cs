using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Taking food out of a fire at any time, as a player does (16.11: «НПС должен иметь возможность вытащить
    /// предмет из костра, даже если процесс уже начался» — PlayerE's cattail roots, given for planting, went into a firepit
    /// and a resident could not get them back). `fireout [what=] [firepit=[x,y,z] | x= z=] [r=16]` (and `roast take=true`):
    /// what lies in the input slot (raw, half cooked) and in the output slot goes into the bag, as shift + click takes it.
    /// A pot is left alone (PotOffIdle: a stew is a cook's). Only the bot's own roast of the last half hour is taken whatever
    /// is going on at the fire; another's food only when no one is at the fire (the RawOffIdle rule: a bot at work or a
    /// player within 5 blocks tends it), `force=true` aside.
    /// `done=true` (16.11 «Проба» Зарево: «очень много костров с неснятым жареным мясом» — roasts cut off by a new order or a
    /// restart left their done pieces in the output of 4 fires for a day): only what lies finished in the OUTPUT, whoever
    /// put the raw in, as a player clears the fire's output when he passes; the input is left, a bag too full to hold it
    /// leaves it in the fire (nothing dropped on the ground). The residents' routine does it for a fire the eyes report as
    /// holding finished food (Eyes.cs, firefood.py).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>The input or output of a firepit holds something this order names (a pot excepted).</summary>
        bool FireHolds(BlockEntityFirepit f, System.Func<ItemStack, bool> named, bool doneOnly = false)
        {
            if (f == null) return false;
            if (doneOnly) return f.Inventory[2].Itemstack != null && named(f.Inventory[2].Itemstack);
            ItemStack inp = f.Inventory[1].Itemstack, outp = f.Inventory[2].Itemstack;
            if (inp != null && !(inp.Collectible is BlockCookingContainer) && !(inp.Collectible is BlockCookedContainerBase) && named(inp)) return true;
            return outp != null && named(outp);
        }

        IEnumerable<object> FireOutSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string what = (string)o["what"] ?? (string)o["text"];
            System.Func<ItemStack, bool> named = what == null ? (System.Func<ItemStack, bool>)(st => true) : Matcher(what);
            bool force = (bool?)o["force"] ?? false;
            bool doneOnly = (bool?)o["done"] ?? false;
            BlockPos fp = null;
            int r = o["x"] != null ? 4 : Math.Max(2, Math.Min(48, (int?)o["r"] ?? 16));
            var a = o["firepit"] as JArray;
            if (a != null && a.Count >= 3) fp = new BlockPos((int)a[0], (int)a[1], (int)a[2], 0);
            else
            {
                Vec3d near = o["x"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
                double best = double.MaxValue;
                foreach (BlockPos p in FindBlocks(near, r, 8, b => b is BlockFirepit && b.Code.Path.IndexOf("construct", StringComparison.Ordinal) < 0, 30))
                {
                    var f = ba.GetBlockEntity(p) as BlockEntityFirepit;
                    if (!FireHolds(f, named, doneOnly)) continue;
                    double d = HorizDist(near, new Vec3d(p.X + 0.5, p.Y, p.Z + 0.5));
                    if (roastFireAt != null && roastFireAt.Equals(p) && Seconds - roastFireT < 1800) d -= 1000;     // its own roast first
                    if (d < best) { best = d; fp = p; }
                }
                if (fp == null) throw new TaskFail("no firepit with " + (what ?? "food") + " in its input or output within " + r + " m of " + P(new BlockPos((int)Math.Floor(near.X), (int)near.Y, (int)Math.Floor(near.Z), 0)));
            }
            var be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            if (be == null) throw new TaskFail("no firepit at " + P(fp));
            if (!FireHolds(be, named, doneOnly))
                throw new TaskFail("nothing to take out of the firepit at " + P(fp) + ": input " + (be.Inventory[1].Empty ? "empty" : CodeOf(be.Inventory[1]) + " x" + be.Inventory[1].StackSize)
                    + ", output " + (be.Inventory[2].Empty ? "empty" : CodeOf(be.Inventory[2]) + " x" + be.Inventory[2].StackSize)
                    + (what != null ? " (asked for " + what + "; a pot is taken with `meal`/`crock`, not here)" : ""));
            bool mine = roastFireAt != null && roastFireAt.Equals(fp) && Seconds - roastFireT < 1800;
            // Not named, and the fire is this bot's own: only what it put in (a neighbour's piece beside it, or another's
            // stack, stays); the output is its own as long as the input is. Not its own and nobody at it: all there is.
            string ownCode = what == null && mine && !doneOnly ? roastFireCode : null;
            if (!mine && !force && FireTended(fp))
                throw new TaskFail("someone is at the fire at " + P(fp) + " (a cook at work or a player by it): that food is theirs — wait until nobody is at it, or take back only your own roast", "busy");
            foreach (object s in ReachFor(fp)) yield return s;
            be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            if (be == null) throw new TaskFail("the firepit is gone");
            FaceTowards(new Vec3d(fp.X + 0.5, fp.Y + 0.3, fp.Z + 0.5));
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            var took = new List<string>();
            var drop = new Vec3d(fp.X + 0.5, fp.Y + 1.0, fp.Z + 0.5);
            bool full = false;
            foreach (int k in doneOnly ? new[] { 2 } : new[] { 1, 2 })
            {
                ItemSlot slot = be.Inventory[k];
                ItemStack st = slot.Itemstack;
                if (st == null || !named(st)) continue;
                if (ownCode != null)
                {
                    ItemStack inp = be.Inventory[1].Itemstack;
                    bool inputOurs = inp == null || inp.Collectible.Code.Path == ownCode;
                    if (k == 1 ? st.Collectible.Code.Path != ownCode : !inputOurs) continue;
                }
                if (k == 1 && (st.Collectible is BlockCookingContainer || st.Collectible is BlockCookedContainerBase)) continue;
                ItemStack whole = slot.TakeOutWhole();
                slot.MarkDirty();
                took.Add(CodeOf(whole) + " x" + whole.StackSize + (k == 1 ? " (input)" : " (output)"));
                int total = whole.StackSize;
                ItemStack rest = PutInBag(whole);
                if (rest != null && doneOnly)
                {
                    // no place for it: back into the fire's output, not on the ground (the routine tried it at a full bag)
                    slot.Itemstack = rest;
                    slot.MarkDirty();
                    full = true;
                    int kept = total - rest.StackSize;
                    if (kept <= 0) took.RemoveAt(took.Count - 1);
                    else took[took.Count - 1] = CodeOf(rest) + " x" + kept + " (output; the rest x" + rest.StackSize + " stays: the bag is full)";
                }
                else if (rest != null) sapi.World.SpawnItemEntity(rest, drop);
            }
            if (took.Count == 0 && full) throw new TaskFail("my bag is full: nothing taken out of the fire at " + P(fp), "full");
            if (took.Count == 0) throw new TaskFail("nothing of mine to take out of the fire at " + P(fp) + " (without what= only what I put in is taken; name it: fireout what=<code>)");
            SaveBag();
            SyncGear();
            be.MarkDirty(true);
            if (be.Inventory[1].Empty && mine) roastFireAt = null;
            job.Status = "took out of the fire at " + P(fp) + ": " + string.Join(", ", took.ToArray()) + "; " + CarriedText();
        }
    }
}
