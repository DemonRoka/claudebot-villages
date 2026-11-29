using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        static readonly MethodInfo MilkReadyMethod = typeof(EntityBehaviorMilkable).GetMethod("CanMilk", BindingFlags.Instance | BindingFlags.NonPublic);

        bool MilkReady(Entity e)
        {
            var milk = e.GetBehavior<EntityBehaviorMilkable>();
            if (milk == null || !e.Alive) return false;
            if (MilkReadyMethod == null) throw new TaskFail("this game version has no milk readiness check");
            return (bool)MilkReadyMethod.Invoke(milk, null);
        }

        bool EmptyMilkContainer(ItemStack stack)
        {
            var container = stack == null ? null : stack.Collectible as BlockLiquidContainerBase;
            return container != null && container.GetBehavior<BlockBehaviorMilkingContainer>() != null
                && container.CapacityLitres > 0 && container.GetContent(stack) == null;
        }

        /// <summary>The milking containers carried that are not empty, and what is in them (17.10 23:53, e204: Аве's
        /// woodbucket held rot x2, and «need an empty milking container» sent her agent to tell the player the mod does not
        /// take a wooden bucket).</summary>
        string FullMilkContainers()
        {
            var parts = new List<string>();
            var slots = new List<ItemSlot> { bot.RightHandItemSlot };
            for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            foreach (ItemSlot slot in slots)
            {
                ItemStack s = slot.Itemstack;
                var c = s == null ? null : s.Collectible as BlockLiquidContainerBase;
                if (c == null || c.GetBehavior<BlockBehaviorMilkingContainer>() == null) continue;
                ItemStack inside = c.GetContent(s);
                if (inside != null) parts.Add(s.Collectible.Code.Path + " holds " + inside.StackSize + " " + inside.Collectible.Code.Path);
            }
            // The milk is kept in its bucket (19.10 e364: the hint «take-empty takes a clean one» sent Аве after a clean bucket
            // five times in an hour while her only one stood full at the milk point — that full bucket was the reserve).
            return parts.Count == 0
                ? "; I carry none: milk mode=take-empty pos=<the milk store> takes one if an empty one lies there; else a second "
                  + "bucket (recipe woodbucket), or the milk of a full one poured into a barrel (milk mode=store-milk pos=<a barrel>)"
                : "; not empty: " + string.Join(", ", parts.ToArray()) + " — milk is kept in its bucket: put it away full (milk "
                  + "mode=store-milk pos=<the milk store>), or pour it into a barrel there to keep the bucket (pos=<a barrel>)";
        }

        Vec3d MilkAim(Entity e) => e.ServerPos.XYZ.AddCopy(0, Math.Max(0.4, e.LocalEyePos.Y * 0.7), 0);

        bool CanReachAnimal(Vec3d feet, Entity animal)
        {
            Vec3d eye = EyeAt(feet), aim = MilkAim(animal);
            double distance = eye.DistanceTo(aim);
            if (distance > Reach - 0.3 || distance < 0.01) return false;
            Vec3d end = aim.AddCopy((aim.X-eye.X)/distance*0.2, (aim.Y-eye.Y)/distance*0.2, (aim.Z-eye.Z)/distance*0.2);
            BlockSelection block = null;
            EntitySelection entity = null;
            var ba = sapi.World.BlockAccessor;
            sapi.World.RayTraceForSelection(eye, end, ref block, ref entity,
                (p,b) => (b.GetCollisionBoxes(ba,p) ?? new Cuboidf[0]).Length > 0,
                e => e.EntityId == animal.EntityId);
            return block == null && entity != null && entity.Entity.EntityId == animal.EntityId;
        }

        IEnumerable<object> ReachMilkAnimal(Entity animal)
        {
            if (CanReachAnimal(bot.ServerPos.XYZ, animal)) yield break;
            var points = new List<Vec3d>();
            var at = animal.ServerPos.AsBlockPos;
            for (int x=at.X-3; x<=at.X+3; x++)
            for (int z=at.Z-3; z<=at.Z+3; z++)
            for (int y=at.Y-1; y<=at.Y+1; y++)
            {
                var cell = new BlockPos(x,y,z,0);
                double feet;
                if (!StandIn(cell,out feet) || !Free(cell.UpCopy())) continue;
                var point = new Vec3d(x+0.5,feet,z+0.5);
                if (point.DistanceTo(animal.ServerPos.XYZ)<0.9 || !CanReachAnimal(point,animal)) continue;
                points.Add(point);
            }
            points.Sort((a,b) => a.SquareDistanceTo(bot.ServerPos.XYZ).CompareTo(b.SquareDistanceTo(bot.ServerPos.XYZ)));
            string why = null;
            for (int i=0; i<Math.Min(4,points.Count); i++)
            {
                var walk = WalkTo(points[i],0.3,15).GetEnumerator();
                while (true)
                {
                    bool more;
                    try { more=walk.MoveNext(); }
                    catch (TaskFail failed) { why=failed.Message; break; }
                    if (!more) break;
                    yield return walk.Current;
                }
                if (CanReachAnimal(bot.ServerPos.XYZ,animal)) yield break;
            }
            throw new TaskFail("cannot reach the animal without an obstruction" + (why==null ? "" : ": "+why));
        }

        /// <summary>milk [entity=id] [pos=] [r=16] [look=true]: one animal, the game's own milking behavior.</summary>
        IEnumerable<object> MilkSkill(JObject o)
        {
            string mode=(string)o["mode"];
            if (!string.IsNullOrEmpty(mode))
            {
                foreach (object step in DairySkill(o,mode)) yield return step;
                yield break;
            }
            bool look=(bool?)o["look"] ?? false;
            int radius=Math.Max(1,Math.Min(32,(int?)o["r"] ?? 16));
            long id=(long?)o["entity"] ?? 0;
            Vec3d center=o["pos"]!=null || o["x"]!=null ? TargetOf(o) : bot.ServerPos.XYZ;
            var animals=new List<Entity>();
            foreach (Entity e in sapi.World.GetEntitiesAround(center,radius,8,
                e => IsAnimal(e) && e.GetBehavior<EntityBehaviorMilkable>()!=null && (id==0 || e.EntityId==id))) animals.Add(e);
            animals.Sort((a,b) => a.ServerPos.XYZ.SquareDistanceTo(bot.ServerPos.XYZ).CompareTo(b.ServerPos.XYZ.SquareDistanceTo(bot.ServerPos.XYZ)));
            if (look)
            {
                if ((bool?)o["compact"] ?? false)
                {
                    var facts=new JArray();
                    foreach (Entity e in animals)
                        facts.Add(new JObject { ["id"]=e.EntityId,["generation"]=e.WatchedAttributes.GetInt("generation",0),
                            ["ready"]=MilkReady(e),["busy"]=e.GetBehavior<EntityBehaviorMilkable>().IsBeingMilked,
                            ["stress"]=e.WatchedAttributes.GetFloat("stressLevel",0) });
                    job.Status=new JObject { ["kind"]="dairy-herd-v1",["animals"]=facts }.ToString(Newtonsoft.Json.Formatting.None);
                    yield break;
                }
                var reports=new List<string>();
                foreach (Entity e in animals)
                {
                    var milk=e.GetBehavior<EntityBehaviorMilkable>();
                    var info=new StringBuilder(); milk.GetInfoText(info);
                    reports.Add(e.EntityId+" "+e.Code.ToShortString()+" at "+P(e.ServerPos.XYZ)
                        +" generation="+e.WatchedAttributes.GetInt("generation",0)
                        +" ready="+MilkReady(e)+" busy="+milk.IsBeingMilked
                        +" stress="+N(e.WatchedAttributes.GetFloat("stressLevel",0))+"; "+NoTags(info.ToString()).Trim());
                }
                job.Status=reports.Count==0 ? "no milkable animals in this area" : string.Join(" | ",reports.ToArray());
                yield break;
            }
            Entity target=null;
            foreach (Entity e in animals)
            {
                if (MilkReady(e) && !e.GetBehavior<EntityBehaviorMilkable>().IsBeingMilked
                    && WorkBlocked(e.ServerPos.AsBlockPos,ForPlayer(o))==null) { target=e; break; }
            }
            if (target==null) throw new TaskFail("no animal ready for milking here (birth, daily cooldown, stress, or access)");
            if (!Equip(EmptyMilkContainer)) throw new TaskFail("need an empty milking container in my bag (a bucket)" + FullMilkContainers());
            ItemSlot vessel=bot.RightHandItemSlot;
            ItemStack original=vessel.Itemstack;
            if (vessel.StackSize>1)
            {
                bool room=false;
                for (int i=0;i<bag.Count;i++) if (bag[i].Empty) { room=true; break; }
                if (!room) throw new TaskFail("need a free bag slot to separate a filled bucket from the stack");
            }
            foreach (object step in ReachMilkAnimal(target)) yield return step;
            var behavior=target.GetBehavior<EntityBehaviorMilkable>();
            if (!target.Alive || behavior.IsBeingMilked || !CanReachAnimal(bot.ServerPos.XYZ,target)
                || WorkBlocked(target.ServerPos.AsBlockPos,ForPlayer(o))!=null || !behavior.TryBeginMilking())
                throw new TaskFail("animal not available for milking now");
            FaceTowards(MilkAim(target));
            PlayAnim("interactstatic");
            Progress("milking "+target.EntityId+" "+target.Code.ToShortString());
            double started=Seconds;
            try
            {
                while (Seconds-started<3.1)
                {
                    if (!target.Alive || vessel.Itemstack!=original || !EmptyMilkContainer(vessel.Itemstack)
                        || !CanReachAnimal(bot.ServerPos.XYZ,target)
                        || !behavior.CanContinueMilking(null,(float)(Seconds-started)))
                        throw new TaskFail("milking interrupted: animal moved, became stressed, or container changed");
                    yield return 0.2;
                }
            }
            finally { StopAnim("interactstatic"); }
            // No yield after these checks: validate and complete as one server action.
            if (!target.Alive || !MilkReady(target) || !CanReachAnimal(bot.ServerPos.XYZ,target)
                || vessel.Itemstack!=original || !EmptyMilkContainer(vessel.Itemstack)
                || WorkBlocked(target.ServerPos.AsBlockPos,ForPlayer(o))!=null)
                throw new TaskFail("milking conditions changed before completion");
            var liquid=(BlockLiquidContainerBase)vessel.Itemstack.Collectible;
            ItemStack probe=vessel.Itemstack.Clone(); probe.StackSize=1;
            if (liquid.TryPutLiquid(probe,behavior.GetMilkStack(sapi.World),liquid.CapacityLitres)<=0)
                throw new TaskFail("this container cannot accept the animal's milk");
            var one=new DummySlot(vessel.TakeOut(1));
            float litres=0;
            try
            {
                behavior.MilkingComplete(one,bot);
                litres=liquid.GetCurrentLitres(one.Itemstack);
            }
            finally
            {
                ItemStack left=null;
                if (vessel.Empty) vessel.Itemstack=one.Itemstack;
                else left=PutInBag(one.Itemstack);
                if (left!=null) sapi.World.SpawnItemEntity(left,bot.ServerPos.XYZ.AddCopy(0,0.5,0));
                vessel.MarkDirty(); SaveBag(); SyncGear();
            }
            if (litres<=0) throw new TaskFail("the game's milking action produced no milk");
            job.Status="milked "+target.EntityId+" "+target.Code.ToShortString()+": "+N(litres)+" l; "+CarriedText();
        }
    }
}
