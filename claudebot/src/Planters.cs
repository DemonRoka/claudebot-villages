using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // Native plant-container interaction without a fictitious player. TryPutContents accepts
        // null as the player, transfers one real item and chooses the game's size-specific plant shape.
        IEnumerable<object> PlantContainerSkill(JObject o)
        {
            var at = o["pot"] as JArray;
            if (at == null || at.Count != 3) throw new TaskFail("plant pot needs exact pot=[x,y,z]");
            var p = new BlockPos((int)at[0], (int)at[1], (int)at[2], 0);
            for (int i = 0; i < 40 && LoadArea(p.X - 1, p.Z - 1, p.X + 1, p.Z + 1) > 0; i++) yield return 0.25;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var pot = ba.GetBlockEntity(p) as BlockEntityPlantContainer;
            if (pot == null) throw new TaskFail("no flowerpot or planter at " + P(p));
            string what = What(o, "flower");
            System.Func<ItemStack, bool> named = Matcher(what);
            ItemStack existing = pot.GetContents();
            if ((bool?)o["look"] ?? false)
            {
                job.Status = "plant container at " + P(p) + ": " + (existing == null ? "empty" : CodeOf(existing));
                yield break;
            }
            string denied = UseCheck(p, o, "planter") ?? WorkBlocked(p, ForPlayer(o));
            if (denied != null) throw new TaskFail(denied);
            if (existing != null)
            {
                if (!named(existing)) throw new TaskFail("the planter already holds " + CodeOf(existing) + "; kept intact");
                job.Status = "already planted " + CodeOf(existing) + " at " + P(p) + "; no item spent";
                yield break;
            }
            ItemSlot plant = null;
            var slots = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            foreach (ItemSlot slot in slots)
                if (!slot.Empty && named(slot.Itemstack) && pot.GetProps(slot.Itemstack) != null) { plant = slot; break; }
            if (plant == null) throw new TaskFail("no carried " + what + " suitable for this " + pot.ContainerSize + " plant container");
            foreach (object step in ReachToUse(p)) yield return step;
            FaceTowards(Center(p));
            PlayAnim("interactstatic");
            try { yield return 0.6; }
            finally { StopAnim("interactstatic"); }
            if (!ReferenceEquals(pot, ba.GetBlockEntity(p))) throw new TaskFail("the plant container changed while I approached");
            denied = UseCheck(p, o, "planter") ?? WorkBlocked(p, ForPlayer(o));
            if (denied != null) throw new TaskFail(denied);
            if (pot.GetContents() != null) throw new TaskFail("someone already planted this container; kept intact");
            if (plant.Empty || !named(plant.Itemstack) || pot.GetProps(plant.Itemstack) == null)
                throw new TaskFail("the carried plant changed while I approached");
            string code = CodeOf(plant.Itemstack);
            // No detached stack and no yield across the native transfer: cancellation preserves the item.
            bool put;
            try { put = pot.TryPutContents(plant, null); }
            finally { plant.MarkDirty(); SyncGear(); SaveBag(); }
            ItemStack content = pot.GetContents();
            if (!put || content == null || CodeOf(content) != code)
                throw new TaskFail("the native plant container refused the plant");
            job.Status = "planted 1 " + code + " in " + pot.ContainerSize + " container at " + P(p);
        }
    }
}
