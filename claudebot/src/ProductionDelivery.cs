using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        IEnumerable<object> LiquidGiveSkill(JObject o)
        {
            string code=((string)o["what"] ?? "").TrimStart('='), name=(string)o["player"];
            float litres=(float?)o["n"] ?? 1;
            if(litres<=0 || litres>10) throw new TaskFail("liquid delivery batch must be 0..10 L");
            if(((float?)HeldLiquids()[code] ?? 0)+.0001<litres) throw new TaskFail("not enough liquid for delivery");
            System.Func<ItemStack,bool> empty=st=>st?.Collectible is BlockLiquidContainerTopOpened v && v.GetContent(st)==null && v.CapacityLitres>=litres;
            foreach(object s in GatherSome(empty,1,new int[1])) yield return s;
            Entity who=Someone(name);if(who==null) throw new TaskFail("recipient is not in the world");
            foreach(object s in WalkTo(who.ServerPos.XYZ,1.8)) yield return s;
            who=Someone(name);
            if(who==null || who.ServerPos.DistanceTo(bot.ServerPos.XYZ)>3.5) throw new TaskFail("recipient moved away");
            PlayAnim("interactstatic");yield return .8;StopAnim("interactstatic");
            ItemSlot vessel=null;
            foreach(var slot in ProductionSlots()) if(empty(slot.Itemstack)){vessel=slot;break;}
            if(vessel==null) throw new TaskFail("need an empty delivery vessel; existing liquid preserved");
            vessel=ProductionSingleVessel(vessel);
            var package=vessel.Itemstack;var container=(BlockLiquidContainerBase)package.Collectible;
            float poured=0;
            foreach(var source in ProductionSlots())
            {
                if(source==vessel) continue;
                if(!(source.Itemstack?.Collectible is BlockLiquidContainerBase from)) continue;
                while(!source.Empty && poured+.0001<litres)
                {
                    var liquid=from.GetContent(source.Itemstack);if(liquid?.Collectible.Code.Path!=code) break;
                    var single=ProductionSingleVessel(source);
                    int accepted=ProductionFillVessel(container,package,liquid,litres-poured);
                    if(accepted<=0) break;
                    from.TryTakeContent(single.Itemstack,accepted);single.MarkDirty();poured+=accepted/LiquidUnits(liquid);
                }
                if(poured+.0001>=litres) break;
            }
            vessel.MarkDirty();SaveBag();
            if(poured+.0001<litres) throw new TaskFail("delivery vessel partially filled; liquid remains in my bag");
            package=vessel.TakeOut(1);ItemStack rest=package;
            var toBot=BotOf(who);
            if(toBot!=null) rest=toBot.Receive(package,botName);
            else if(who is EntityPlayer ep && ep.Player.InventoryManager.TryGiveItemstack(package,true)) rest=null;
            if(rest!=null)
            {
                vessel.Itemstack=rest;vessel.MarkDirty();SaveBag();
                throw new TaskFail("liquid not handed over; recipient bag full or transfer incomplete");
            }
            SaveBag();SyncGear();
            job.Status="gave "+NameOf(who)+" "+litres.ToString("0.###",System.Globalization.CultureInfo.InvariantCulture)+" "+code+"; in a vessel";
        }
    }
}
