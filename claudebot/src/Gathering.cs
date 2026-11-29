using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        Vec3d gatheringSeat;
        bool GatheringFree(Vec3d point)
        {
            foreach (ClaudeBotSystem other in mgr.Bots)
                if (other != this && other.InWorld && other.gatheringSeat != null && other.gatheringSeat.DistanceTo(point)<0.9) return false;
            foreach (Entity e in sapi.World.GetEntitiesAround(point,0.75f,1.5f,e=>e!=bot && e.Alive && e is EntityAgent))
                if (HorizDist(e.ServerPos.XYZ,point)<0.75) return false;
            return true;
        }
        IEnumerable<object> WalkToGathering(Vec3d center)
        {
            if (center.DistanceTo(bot.ServerPos.XYZ)>256) throw new TaskFail("meeting place too far for a local approach; travel first","blocked");
            LoadArea((int)center.X-4,(int)center.Z-4,(int)center.X+4,(int)center.Z+4);
            yield return 0.5;
            var candidates=new List<Vec3d>();
            var ba=sapi.World.BlockAccessor;
            for (int dx=-3;dx<=3;dx++) for (int dz=-3;dz<=3;dz++) for (int dy=-2;dy<=2;dy++) {
                if (dx==0 && dz==0 || dx*dx+dz*dz>10) continue;
                var p=new BlockPos((int)Math.Floor(center.X)+dx,(int)Math.Floor(center.Y)+dy,(int)Math.Floor(center.Z)+dz,0);
                if (ba.GetChunkAtBlockPos(p)==null || !Standable(p) || WorkBlocked(p,talkPartner)!=null || ba.GetBlock(p,BlockLayersAccess.Fluid).Id!=0) continue;
                string code=ba.GetBlock(p).Code.Path;
                string below=ba.GetBlock(p.DownCopy()).Code.Path;
                if (below.StartsWith("table-") || below.StartsWith("firepit") || below.StartsWith("forge") || below.StartsWith("pitkiln") || below.StartsWith("bloomery")) continue;
                bool bench=code.StartsWith("plankslab-") && code.Contains("-down-");
                if (ba.GetBlock(p).Id!=0 && ba.GetBlock(p).Replaceable<6000 && !bench) continue;
                var pos=new Vec3d(p.X+0.5,p.Y+(bench?0.5:0),p.Z+0.5);
                if (GatheringFree(pos)) candidates.Add(pos);
            }
            candidates.Sort((a,b)=> {
                bool ba0=sapi.World.BlockAccessor.GetBlock(a.AsBlockPos).Code.Path.StartsWith("plankslab-");
                bool bb0=sapi.World.BlockAccessor.GetBlock(b.AsBlockPos).Code.Path.StartsWith("plankslab-");
                return ba0!=bb0 ? (ba0?-1:1) : bot.ServerPos.XYZ.SquareDistanceTo(a).CompareTo(bot.ServerPos.XYZ.SquareDistanceTo(b));
            });
            int attempts=0;
            foreach (Vec3d pos in candidates) {
                if (++attempts>6) break;
                if (!GatheringFree(pos)) continue;
                gatheringSeat=pos;
                bool reached=true;
                using (IEnumerator<object> walk=WalkTo(pos,0.25).GetEnumerator()) {
                    while (true) {
                        object step;
                        try { if (!walk.MoveNext()) break; step=walk.Current; }
                        catch (TaskFail) { reached=false;break; }
                        yield return step;
                    }
                }
                if (reached && GatheringFree(pos) && HorizDist(bot.ServerPos.XYZ,pos)<0.6) {
                    FaceTowards(center);Progress("reached meeting place at "+P(pos));yield break;
                }
                gatheringSeat=null;
            }
            throw new TaskFail("no free reachable seat at the meeting place","blocked");
        }
    }
}
