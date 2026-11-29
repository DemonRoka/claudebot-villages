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
        static float DairyMilk(ItemStack stack)
        {
            var liquid = stack == null ? null : stack.Collectible as BlockLiquidContainerBase;
            var content = liquid == null ? null : liquid.GetContent(stack);
            return content != null && content.Collectible.Code.Path == "milkportion"
                ? liquid.GetCurrentLitres(stack) * stack.StackSize : 0;
        }

        static float DairyLiquidLitres(ItemStack content)
        {
            var props=content==null ? null : BlockLiquidContainerBase.GetContainableProps(content);
            return props!=null && props.ItemsPerLitre>0 ? content.StackSize/props.ItemsPerLitre : 0;
        }

        static bool DairyIsMilk(ItemStack content) => content!=null && content.Collectible.Code.Path=="milkportion";

        static bool DairyBarrelAccepts(BlockEntityBarrel barrel)
        {
            return !barrel.Sealed && barrel.Inventory[0].Empty
                && (barrel.Inventory[1].Empty || DairyIsMilk(barrel.Inventory[1].Itemstack));
        }

        JObject DairyContents(IEnumerable<ItemSlot> slots)
        {
            float litres = 0;
            int empty = 0, full = 0, free = 0;
            foreach (ItemSlot slot in slots)
            {
                if (slot == null) continue;
                if (slot.Empty) { free++; continue; }
                if (EmptyMilkContainer(slot.Itemstack)) empty += slot.StackSize;
                float milk = DairyMilk(slot.Itemstack);
                litres += milk;
                if (milk > 0) full += slot.StackSize;
            }
            return new JObject { ["milkLitres"] = Math.Round(litres, 3), ["milkContainers"] = full,
                ["emptyContainers"] = empty, ["freeSlots"] = free };
        }

        JObject DairyStock(JObject order)
        {
            var result = new JObject { ["kind"] = "dairy-stock-v1", ["carried"] = DairyContents(CraftSlots()) };
            var requested = order["stores"] as JArray;
            if (requested == null || requested.Count > 8) throw new TaskFail("milk stock needs stores=[[x,y,z],...] (at most 8)");
            var stores = new JArray();
            var seen = new HashSet<long>();
            foreach (JToken raw in requested)
            {
                var xyz = raw as JArray;
                if (xyz == null || xyz.Count != 3) throw new TaskFail("each milk store needs [x,y,z]");
                var pos = new BlockPos((int)xyz[0], (int)xyz[1], (int)xyz[2], 0);
                if (!seen.Add(Key(pos))) continue;
                var record = new JObject { ["pos"] = new JArray(pos.X,pos.Y,pos.Z), ["available"] = false };
                var ba = sapi.World.BlockAccessor;
                if (ba.GetChunkAtBlockPos(pos) == null) record["reason"] = "unloaded";
                else if (Locked(pos)) record["reason"] = "locked";
                else
                {
                    var be = ba.GetBlockEntity(pos) as BlockEntityContainer;
                    var barrel=be as BlockEntityBarrel;
                    if (barrel!=null)
                    {
                        var content=barrel.Inventory[1].Itemstack;
                        record["type"]="barrel"; record["available"]=true;
                        record["milkLitres"]=DairyIsMilk(content) ? DairyLiquidLitres(content) : 0;
                        record["milkContainers"]=0; record["emptyContainers"]=0; record["freeSlots"]=0;
                        record["freeLitres"]=DairyBarrelAccepts(barrel)
                            ? Math.Max(0,barrel.CapacityLitres-DairyLiquidLitres(content)) : 0;
                        record["sealed"]=barrel.Sealed;
                        record["liquid"]=content==null ? null : content.Collectible.Code.ToShortString();
                    }
                    else if (be == null || !IsStore(be)) record["reason"] = "not a household store";
                    else
                    {
                        record.Merge(DairyContents(be.Inventory));
                        record["available"] = true;
                    }
                }
                stores.Add(record);
            }
            result["stores"] = stores;
            return result;
        }

        IEnumerable<object> DairyStoreMilk(BlockPos pos, int limit)
        {
            if (Locked(pos)) throw new TaskFail("the milk store is locked");
            foreach (object step in ReachToUse(pos)) yield return step;
            var be = sapi.World.BlockAccessor.GetBlockEntity(pos) as BlockEntityContainer;
            if (be is BlockEntityBarrel)
            {
                foreach (object step in DairyPourMilk(pos,(BlockEntityBarrel)be,limit)) yield return step;
                yield break;
            }
            if (be == null || !IsStore(be)) throw new TaskFail("no household store at " + P(pos));
            if (Locked(pos)) throw new TaskFail("the milk store was locked before use");
            int moved = 0;
            float litres = 0;
            var inventory = be.Inventory;
            bool crate = be is BlockEntityCrate;
            CollectibleObject crateKind = null;
            if (crate) for (int i=0;i<inventory.Count && crateKind==null;i++)
                if (!inventory[i].Empty) crateKind=inventory[i].Itemstack.Collectible;
            FaceTowards(new Vec3d(pos.X+0.5,pos.Y+0.5,pos.Z+0.5));
            Lid(pos,true);
            try
            {
                yield return 0.6;
                // The right hand is a real source slot too: a full bag must not
                // prevent putting a just-filled bucket away or hide it in memory.
                foreach (ItemSlot source in CraftSlots())
                {
                    if (source.Empty || DairyMilk(source.Itemstack)<=0 || moved>=limit) continue;
                    if (crate && crateKind!=null && source.Itemstack.Collectible!=crateKind) continue;
                    for (int i=0;i<inventory.Count && !source.Empty && moved<limit;i++)
                    {
                        float perBucket=DairyMilk(source.Itemstack)/source.StackSize;
                        var kind=source.Itemstack.Collectible;
                        int count=source.TryPutInto(sapi.World,inventory[i],Math.Min(limit-moved,source.StackSize));
                        if (count<=0) continue;
                        if (crate && crateKind==null) crateKind=kind;
                        moved+=count; litres+=perBucket*count;
                        source.MarkDirty(); inventory[i].MarkDirty();
                        // Save each atomic transfer before another animation tick.
                        SaveBag(); SyncGear(); be.MarkDirty(true);
                    }
                    yield return 0.15;
                }
            }
            finally { Lid(pos,false); }
            if (moved==0) throw new TaskFail("no milk containers stored: none carried or store cannot accept them");
            job.Status="stored milk: "+N(litres)+" l in "+moved+" containers at "+P(pos);
        }

        IEnumerable<object> DairyPourMilk(BlockPos pos, BlockEntityBarrel barrel, int limit)
        {
            FaceTowards(new Vec3d(pos.X+0.5,pos.Y+0.8,pos.Z+0.5));
            yield return 0.6;
            int handled=0;
            float litres=0;
            foreach (ItemSlot source in CraftSlots())
            {
                while (!source.Empty && DairyMilk(source.Itemstack)>0 && handled<limit)
                {
                    if (Locked(pos) || sapi.World.BlockAccessor.GetBlockEntity(pos)!=barrel)
                        throw new TaskFail("milk barrel access changed");
                    if (!DairyBarrelAccepts(barrel)) throw new TaskFail("milk needs an open barrel without other liquid or ingredients");
                    float room=barrel.CapacityLitres-DairyLiquidLitres(barrel.Inventory[1].Itemstack);
                    if (room<=0.001f) break;
                    bool split=source.StackSize>1;
                    if (split)
                    {
                        bool free=false;
                        for(int i=0;i<bag.Count;i++) if(bag[i].Empty) { free=true; break; }
                        if(!free) throw new TaskFail("need a free bag slot to separate the emptied working vessel");
                    }
                    // Use the same liquid transfer as the game's barrel click.
                    // A stacked bucket is separated before its content changes.
                    ItemStack one=split ? source.TakeOut(1) : source.Itemstack;
                    try
                    {
                        var vessel=(BlockLiquidContainerBase)one.Collectible;
                        var content=vessel.GetContent(one);
                        var target=sapi.World.BlockAccessor.GetBlock(pos) as BlockBarrel;
                        if(target==null) throw new TaskFail("the milk barrel disappeared");
                        float itemsPerLitre=BlockLiquidContainerBase.GetContainableProps(content).ItemsPerLitre;
                        int moved=target.TryPutLiquid(pos,content,room);
                        if(moved<=0) break;
                        vessel.TryTakeContent(one,moved);
                        litres+=moved/itemsPerLitre;
                        handled++;
                    }
                    finally
                    {
                        if(split)
                        {
                            var left=PutInBag(one);
                            if(left!=null) sapi.World.SpawnItemEntity(left,bot.ServerPos.XYZ.AddCopy(0,0.5,0));
                        }
                        source.MarkDirty(); barrel.Inventory[1].MarkDirty();
                        SaveBag(); SyncGear(); barrel.MarkDirty(true);
                    }
                    yield return 0.15;
                }
            }
            StoreLookClose(pos);                // it stood over the open barrel: that is its look
            if(litres<=0) throw new TaskFail("no milk poured: no carried milk or the barrel is full");
            job.Status="poured milk: "+N(litres)+" l into barrel at "+P(pos)+"; working vessels retained";
        }

        IEnumerable<object> DairySkill(JObject order, string mode)
        {
            if (mode=="stock")
            {
                job.Status=DairyStock(order).ToString(Newtonsoft.Json.Formatting.None);
                yield break;
            }
            if (mode!="take-empty" && mode!="store-milk") throw new TaskFail("milk mode: stock, take-empty, store-milk");
            BlockPos pos=ContainerArg(order,null);
            if (Locked(pos)) throw new TaskFail("the milk store is locked");
            if (mode=="take-empty")
            {
                int before=CountCarried(EmptyMilkContainer);
                string none=null;
                IEnumerator<object> take=TakeFrom(pos,EmptyMilkContainer,1,false).GetEnumerator();
                while (true)
                {
                    try { if (!take.MoveNext()) break; }
                    catch (TaskFail f) { none=f.Message; break; }
                    yield return take.Current;
                }
                if (none!=null)
                {
                    // What lies there, seen now from beside it: the full buckets are the milk itself (19.10 e364: «no
                    // matching items» told Аве nothing, and her agent looked for an empty bucket that was not to be had).
                    var store=sapi.World.BlockAccessor.GetBlockEntity(pos) as BlockEntityContainer;
                    // (only when it did open it: «no matching items» is the take's own word after the lid)
                    JObject there=store==null || store is BlockEntityBarrel || !none.StartsWith("no matching items") ? null : DairyContents(store.Inventory);
                    if (there!=null && (int)there["milkContainers"]>0)
                        none="no empty milking container at "+P(pos)+": "+there["milkContainers"]+" there hold milk ("
                            +there["milkLitres"]+" l) — milk is kept in its bucket, that is the reserve; to milk more: a second "
                            +"bucket (recipe woodbucket), or a full one's milk poured into a barrel (milk mode=store-milk pos=<a barrel>)";
                    throw new TaskFail(none);
                }
                SaveBag(); SyncGear();
                if (CountCarried(EmptyMilkContainer)<=before) throw new TaskFail("no empty milking container taken");
                job.Status="took 1 empty milking container from "+P(pos);
            }
            else foreach (object step in DairyStoreMilk(pos,Math.Max(1,Math.Min(16,(int?)order["n"] ?? 1)))) yield return step;
        }
    }
}
