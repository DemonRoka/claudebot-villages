using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.GameContent;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        string ForestFile => Path.ChangeExtension(statePath, ".forestry.json");
        JObject activeForest;
        void ForestPicked(EntityItem item, string code, int taken)
        {
            var r = activeForest ?? ReadForest();
            if(r==null || r["trunk"]==null || (string)r["phase"]=="done" || (string)r["phase"]=="cancelled" || taken<=0) return;
            if(r["before"] is JArray was) foreach(var id in was) if((long)id==item.EntityId)return;     // (an older record may lack it)
            if(HorizDist(item.ServerPos.XYZ,Center(ForestPos(r)))>((double?)r["dropRadius"]??12))return;
            var got=(JObject)r["collected"];got[code]=((int?)got[code]??0)+taken;SaveForest(r);
        }
        JObject ReadForest()
        {
            if(!File.Exists(ForestFile))return null;
            using(var stream=new FileStream(ForestFile,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
            using(var reader=new StreamReader(stream))return JObject.Parse(reader.ReadToEnd());
        }
        void SaveForest(JObject r)
        {
            WorkFileWritten();      // the state reads it afresh (State.cs Known)
            r["updated"] = Seconds;
            string tmp = ForestFile + ".tmp";
            File.WriteAllText(tmp, r.ToString());
            for(int attempt=0;;attempt++)
            {
                try { if (File.Exists(ForestFile)) File.Replace(tmp, ForestFile, null); else File.Move(tmp, ForestFile);break; }
                catch(IOException) when(attempt<5) { System.Threading.Thread.Sleep(20*(attempt+1)); }
                catch(UnauthorizedAccessException) when(attempt<5) { System.Threading.Thread.Sleep(20*(attempt+1)); }
            }
        }
        BlockPos ForestPos(JObject r)
        {
            var p = (JArray)r["trunk"];
            return new BlockPos((int)p[0], (int)p[1], (int)p[2], 0);
        }
        void ForestRoom()
        {
            int empty = 0;
            foreach (var slot in bag) if (slot.Empty) empty++;
            if (empty < 2) throw new TaskFail("forestry: keep two empty bag slots before cutting; unload, then chop resume=true", "bag_full");
        }
        List<EntityItem> ForestDrops(JObject r)
        {
            var found = new List<EntityItem>();
            if (r["trunk"] == null) return found;
            var before = new HashSet<long>();
            if (r["before"] is JArray was) foreach (var id in was) before.Add((long)id);     // (an older record may lack it)
            foreach (Entity e in sapi.World.GetEntitiesAround(Center(ForestPos(r)), (float?)r["dropRadius"] ?? 12, 48,
                e => e is EntityItem && e.Alive && !before.Contains(e.EntityId)))
            {
                var ei = (EntityItem)e;
                if (ei.Itemstack != null && ei.Itemstack.StackSize > 0 && !mgr.LeftAlone(ei,this) && !mgr.PlayersThing(ei,bot)) found.Add(ei);
            }
            found.Sort((a,b) => a.ServerPos.XYZ.DistanceTo(bot.ServerPos.XYZ).CompareTo(b.ServerPos.XYZ.DistanceTo(bot.ServerPos.XYZ)));
            return found;
        }
        void ForestRemainder(JObject r)
        {
            var rows = new JArray();
            foreach (var ei in ForestDrops(r)) rows.Add(new JObject { ["id"] = ei.EntityId, ["code"] = CodeOf(ei.Itemstack),
                ["n"] = ei.Itemstack.StackSize, ["pos"] = new JArray(ei.ServerPos.X,ei.ServerPos.Y,ei.ServerPos.Z) });
            r["remainingDrops"] = rows;
            if(r["trunk"]!=null) r["trunkStanding"] = IsTreeWood(sapi.World.BlockAccessor.GetBlock(ForestPos(r)));
        }
        void ForestEvent(JObject ev, string id)
        {
            var r = ReadForest();
            if (r == null || (string)r["order"] != id) return;
            ev["forestry"] = r.DeepClone();
            if ((string)r["phase"] != "done" && (string)r["phase"] != "cancelled")
                ev["msg"] = (string)ev["msg"] + "; forestry checkpoint: " + (string)r["phase"] +
                    ", tree " + r["trunk"]?.ToString(Newtonsoft.Json.Formatting.None) +
                    ", remaining drop stacks " + ((JArray)r["remainingDrops"]).Count + "; inspect bot.forestry; chop resume=true";
        }
        IEnumerable<object> ChopSkill(JObject request)
        {
            bool resume = (bool?)request["resume"] ?? false;
            JObject saved = ReadForest();
            if ((bool?)request["cancel"] ?? false)
            {
                if(saved != null) { saved["phase"]="cancelled";saved["status"]="cancelled"; SaveForest(saved); }
                job.Status="forestry cancelled; existing tree and ground items remain"; yield break;
            }
            if (resume && (saved == null || (string)saved["phase"]=="done" || (string)saved["phase"]=="cancelled"))
                throw new TaskFail("no unfinished forestry job to resume");
            // A job still searching with nothing felled holds no tree and no drops: a new chop simply replaces it.
            // 17.10 (e201): Михаил's chop at a spot with no oak in r=16 left such a job; the next chop elsewhere was «busy»,
            // and chop resume=true searched the same empty spot again.
            bool idle = saved != null && (string)saved["phase"]=="search" && ((int?)saved["felled"] ?? 0)==0;
            // An unfinished one (a restart broke it off mid-fell): finished first, its logs gathered, as a player goes back to
            // the tree he was cutting — not «busy» (21.10 lab: four of six residents held one after the restarts; every chop
            // was refused, Велимир cancelled his and the logs stayed on the ground, «рубка пропала впустую»).
            if (!resume && saved != null && !idle && (string)saved["phase"]!="done" && (string)saved["phase"]!="cancelled")
            {
                JArray sc = saved["center"] as JArray;
                double away = sc == null || sc.Count < 3 ? 1e9
                    : HorizDist(bot.ServerPos.XYZ, new Vec3d((double)sc[0], (double)sc[1], (double)sc[2]));
                if (away > 64)
                {
                    // Far behind (a walk or a trek since): given up, the new one here.
                    saved["phase"] = "cancelled"; saved["status"] = "cancelled"; SaveForest(saved);
                    Progress("the unfinished felling " + (away > 1e8 ? "with no place" : (int)away + " m off") + " given up");
                    saved = null;
                }
                else if (request["wood"] != null && saved["trunk"] != null && saved["wood"] != null
                    && !((string)saved["wood"]).Contains((string)request["wood"]))
                {
                    // An unfinished felling of another kind (16.11 «Проба», e148: pine asked, the maple left hanging was
                    // resumed — «рубка опять берёт клён, а не сосну»): the asked tree is cut; the maple, never wanted, is let go.
                    Progress("the unfinished felling of " + (string)saved["wood"] + " let go: " + (string)request["wood"] + " asked");
                    saved["phase"] = "cancelled"; saved["status"] = "cancelled"; SaveForest(saved);
                    saved = null;
                }
                else
                {
                    Progress("first the unfinished felling: " + (string)saved["phase"] + " at " + saved["trunk"]?.ToString(Newtonsoft.Json.Formatting.None));
                    resume = true;
                }
            }
            JObject o = resume ? (JObject)saved["request"].DeepClone() : (JObject)request.DeepClone();
            string mode = (string)o["leaves"] ?? "none";
            if(mode!="none" && mode!="prune") throw new TaskFail("chop leaves=none|prune; the agent chooses whether seeds are needed");
            int radius = (int?)o["r"] ?? 16;
            if(radius<1 || radius>64) throw new TaskFail("chop r=1..64");
            int quota = (bool?)o["all"] == true ? ((int?)o["trees"] ?? 32) : 1;
            if(quota<1 || quota>32) throw new TaskFail("chop trees=1..32");
            var r = resume ? saved : new JObject { ["phase"]="search", ["request"]=o.DeepClone(), ["felled"]=0,
                ["leavesCut"]=0, ["collected"]=new JObject(), ["remainingDrops"]=new JArray(), ["skip"]=new JArray() };
            r["order"]=job.Id; r["status"]="running"; SaveForest(r);activeForest=r;
            try
            {
                Vec3d center = resume ? new Vec3d((double)r["center"][0],(double)r["center"][1],(double)r["center"][2]) :
                    (o["x"]!=null || o["pos"]!=null || o["player"]!=null ? TargetOf(o) : bot.ServerPos.XYZ);
                r["center"]=new JArray(center.X,center.Y,center.Z); SaveForest(r);
                int cx=(int)center.X, cz=(int)center.Z;
                for(int i=0;i<40 && LoadArea(cx-radius,cz-radius,cx+radius,cz+radius)>0;i++) yield return .25;
                if(LoadArea(cx-radius,cz-radius,cx+radius,cz+radius)>0) throw new TaskFail("forest area is still loading", "not_loaded");
                if(!resume && o["x"]!=null && o["z"]!=null && o["y"]==null && o["pos"]==null) {
                    center=TargetOf(o);r["center"]=new JArray(center.X,center.Y,center.Z);SaveForest(r);
                }
                int misses=0;
                while((int)r["felled"]<quota)
                {
                    if((string)r["phase"]=="search")
                    {
                        ForestRoom();
                        var skip=new HashSet<long>();foreach(var k in (JArray)r["skip"]) skip.Add((long)k);
                        BlockPos p=FindTreeBase(center,radius,(string)o["wood"],skip,true);
                        if(p==null) {
                            if((int)r["felled"]==0) {
                                // Nothing to resume here: the job ends, and the failure names the nearest such tree beyond r.
                                r["phase"]="cancelled";r["status"]="no tree in r="+radius;
                                BlockPos far=radius<64 ? FindTreeBase(center,Math.Min(64,Math.Max(32,radius*3)),(string)o["wood"],skip,true) : null;
                                throw new TaskFail("no matching tree within r="+radius+" of "+N(center.X)+" "+N(center.Y)+" "+N(center.Z)+
                                    (far!=null ? "; nearest: "+sapi.World.BlockAccessor.GetBlock(far).Code.ToShortString()+" at "+P(far)+", "+
                                        N(Math.Sqrt(Sq(far.X-center.X)+Sq(far.Z-center.Z)))+" m off — chop x="+far.X+" z="+far.Z :
                                        " (find tree wood=... looks up to 512 m; then chop x= z= there)")
                                    +(r["refused"]!=null ? "; "+(string)r["refused"] : ""), r["refused"]!=null && far==null ? "blocked" : "no_item");
                            }
                            break;
                        }
                        // The one break guard (BreakGuard.cs) before the walk: a tree in a claim or by someone's house is left,
                        // the next one sought (one named outright fails with the reason).
                        string refusedTree=BreakRefusal(p,BreakWhy.Work,ForPlayer(o));
                        if(refusedTree!=null) {
                            if(o["x"]!=null || o["pos"]!=null || o["player"]!=null) throw new TaskFail(refusedTree,"blocked");
                            ((JArray)r["skip"]).Add(Key(p));r["refused"]=refusedTree;Progress(refusedTree);SaveForest(r);continue;
                        }
                        ((JArray)r["skip"]).Add(Key(p));r["trunk"]=new JArray(p.X,p.Y,p.Z);
                        r["wood"]=sapi.World.BlockAccessor.GetBlock(p).Code.ToShortString();r["logs"]=TreeLogs(p);
                        float reach=12;foreach(var part in TreeParts(p)) reach=Math.Max(reach,(float)Math.Sqrt(Sq(part.X-p.X)+Sq(part.Z-p.Z))+3);
                        r["dropRadius"]=Math.Min(40,reach);
                        var before=new JArray();foreach(Entity e in sapi.World.GetEntitiesAround(Center(p),(float)r["dropRadius"],48,e=>e is EntityItem)) before.Add(e.EntityId);
                        r["before"]=before;r["phase"]="approach";SaveForest(r);
                    }
                    BlockPos trunk=ForestPos(r);
                    if((string)r["phase"]=="approach")
                    {
                        foreach(object s in Fetch("axe")) yield return s;
                        TaskFail failure=null;
                        using(var walk=ReachTrunk(trunk).GetEnumerator()) {
                            while(true) { bool more;try { more=walk.MoveNext(); } catch(TaskFail e) { failure=e;break; }
                                if(!more)break;yield return walk.Current; }
                        }
                        if(failure!=null) {
                            if(o["x"]!=null || o["pos"]!=null || o["player"]!=null || ++misses>=4) throw failure;
                            r["phase"]="search";SaveForest(r);continue;
                        }
                        r["phase"]=mode=="prune" ? "prune" : "fell";SaveForest(r);
                    }
                    if((string)r["phase"]=="prune")
                    {
                        ForestRoom();r["leavesBefore"]=r["leavesCut"];
                        var prune=new JObject { ["pos"]=r["trunk"].DeepClone(), ["r"]=1,["trees"]=1,["for"]=ForPlayer(o) };
                        using(var it=StripSkill(prune,r).GetEnumerator()) {
                            while(true) { bool more;try { more=it.MoveNext(); }
                                catch(TaskFail e) { if(!e.Message.StartsWith("no reachable"))throw;r["pruneNote"]=e.Message;break; }
                                if(!more)break;yield return it.Current; }
                        }
                        r["phase"]="fell";SaveForest(r);
                    }
                    if((string)r["phase"]=="fell")
                    {
                        ForestRoom();
                        if(IsTreeWood(sapi.World.BlockAccessor.GetBlock(trunk))) {
                            foreach(var part in TreeParts(trunk)) { string why=WorkBlocked(part,ForPlayer(o));if(why!=null)throw new TaskFail(why,"blocked"); }
                            foreach(object s in ChopTree(trunk,r))yield return s;
                        } else { r["phase"]="collect";SaveForest(r); }
                    }
                    if((string)r["phase"]=="collect")
                    {
                        foreach(object s in CollectForest(r))yield return s;
                        if(IsTreeWood(sapi.World.BlockAccessor.GetBlock(trunk))) {
                            r["phase"]="fell";SaveForest(r);
                            // no axe left anywhere on it: it broke on this tree (21.10 lab: Никита told Велимир his borrowed
                            // axe «выпал из рук» — the words said only «inspect axe»)
                            bool axeLeft=BagFind(IsAxeItem)>=0||IsAxeItem(bot.RightHandItemSlot?.Itemstack)||IsAxeItem(bot.LeftHandItemSlot?.Itemstack);
                            throw new TaskFail(axeLeft?"trunk remains after axe strike; inspect axe and resume"
                                :"my axe broke while felling: the trunk still stands; with another axe, chop resume=true", "no_item");
                        }
                        r["felled"]=(int)r["felled"]+1;r["phase"]="search";r.Remove("trunk");SaveForest(r);
                    }
                }
                r["phase"]="done";r["status"]="done";SaveForest(r);
                job.Status="felled "+r["felled"]+" trees; leaves cut "+r["leavesCut"]+"; collected "+r["collected"].ToString(Newtonsoft.Json.Formatting.None)+
                    ((int?)r["leftOutOfReach"]>0 ? "; left out of reach (caught high in crowns) "+r["leftOutOfReach"]+" items" : "")+"; "+CarriedText();
            }
            finally
            {
                if((string)r["phase"]!="done" && (string)r["phase"]!="cancelled")r["status"]="suspended";
                ForestRemainder(r);SaveForest(r);activeForest=null;
            }
        }
        /// <summary>A natural leaf block an item lies in or on (sticks and seeds of a felled crown caught in a neighbour's crown), or null.</summary>
        BlockPos HoldingLeaf(EntityItem ei)
        {
            IBlockAccessor ba=sapi.World.BlockAccessor;
            foreach(double dy in new[]{0.0,-0.05}) {
                var p=new BlockPos((int)Math.Floor(ei.ServerPos.X),(int)Math.Floor(ei.ServerPos.Y+dy),(int)Math.Floor(ei.ServerPos.Z),0);
                Block b=ba.GetBlock(p);
                // Natural crowns are leaves-grown…, leaves-grown1..7-…; a player's leaves are -placed-, fruit trees are someone's.
                if(IsLeaves(b) && !b.Code.Path.Contains("-placed") && !b.Code.Path.StartsWith("fruittree")) return p;
            }
            return null;
        }
        /// <summary>
        /// Picks up what the felled tree dropped. Things lying higher than the bot are not skipped: caught in a crown, the
        /// leaf under them is knocked down as a player would and they fall; up a slope, the bot walks there. What stays out
        /// of reach after that is left, as a player leaves it, and the tree counts as done. 17.10 (e154): sticks on a
        /// neighbour's crown 3-5 blocks up were never tried, and every chop and resume ended in «collection incomplete».
        /// </summary>
        IEnumerable<object> CollectForest(JObject r)
        {
            var tried=new HashSet<long>();double until=Seconds+90, limit=Seconds+600;   // each find gives 30 s more, 10 min a tree at most
            string forPlayer=ForPlayer((JObject)r["request"]??new JObject());
            bool timeUp=true;
            for(int step=0;step<1024 && Seconds<Math.Min(until,limit);step++)
            {
                var drops=ForestDrops(r);if(drops.Count==0)yield break;
                EntityItem next=null, high=null;
                foreach(var ei in drops) {
                    Settle(ei);if(tried.Contains(ei.EntityId))continue;
                    if(ei.ServerPos.Y<=bot.ServerPos.Y+2.5) { next=ei;break; }
                    if(high==null)high=ei;
                }
                if(next==null && high==null) { timeUp=false;break; }     // every thing left was tried and is out of reach
                if(next==null)
                {
                    BlockPos leaf=HoldingLeaf(high);
                    if(leaf!=null)
                    {
                        if(WorkBlocked(leaf,forPlayer)==null) {
                            if(!CanHit(leaf)) foreach(object s in StandToHit(leaf))yield return s;
                            if(CanHit(leaf) && IsLeaves(sapi.World.BlockAccessor.GetBlock(leaf))) {
                                FaceTowards(MidOf(leaf));
                                try { bot.ServerControls.LeftMouseDown=true;yield return 0.55; }
                                finally { if(bot!=null)bot.ServerControls.LeftMouseDown=false; }
                                BreakLeaf(leaf);Progress("knocked down the leaves holding "+CodeOf(high.Itemstack)+" at "+P(leaf));
                                until=Math.Max(until,Seconds+30);yield return 0.3;continue;
                            }
                        }
                        tried.Add(high.EntityId);continue;
                    }
                    var feet=new BlockPos((int)Math.Floor(high.ServerPos.X),(int)Math.Floor(high.ServerPos.Y+0.05),(int)Math.Floor(high.ServerPos.Z),0);
                    Block under=sapi.World.BlockAccessor.GetBlock(feet.DownCopy());
                    // Not lying on ground one can walk to: on top of a neighbour's trunk or a crown is no way up.
                    if(!Standable(feet) || IsTreeWood(under) || IsLeaves(under)) { tried.Add(high.EntityId);continue; }
                    next=high;
                }
                string code=CodeOf(next.Itemstack);int n=next.Itemstack.StackSize;TaskFail fail=null;
                using(var it=PickUp(next).GetEnumerator()) {
                    while(true) { bool more;try { more=it.MoveNext(); }catch(TaskFail e){fail=e;break;}
                        if(!more)break;yield return it.Current; }
                }
                int left=next.Alive && next.Itemstack!=null ? next.Itemstack.StackSize : 0;
                ForestRemainder(r);SaveForest(r);
                if(fail!=null && fail.Message.StartsWith("my bag is full"))throw new TaskFail("forestry collection paused: bag full; unload then chop resume=true","bag_full");
                if(fail!=null || left>0)tried.Add(next.EntityId);
                else until=Math.Max(until,Seconds+30);
            }
            var rest=ForestDrops(r);
            if(rest.Count==0)yield break;
            if(timeUp)throw new TaskFail("forestry collection incomplete: remainingDrops records ground items; free bag space or inspect access, then chop resume=true","blocked");
            int n0=0;var where=new List<string>();
            foreach(var ei in rest) {
                n0+=ei.Itemstack.StackSize;if(where.Count>=3)continue;
                var under=new BlockPos((int)Math.Floor(ei.ServerPos.X),(int)Math.Floor(ei.ServerPos.Y-0.05),(int)Math.Floor(ei.ServerPos.Z),0);
                where.Add(CodeOf(ei.Itemstack)+" at "+N(ei.ServerPos.X)+" "+N(ei.ServerPos.Y)+" "+N(ei.ServerPos.Z)+" on "+sapi.World.BlockAccessor.GetBlock(under).Code.ToShortString());
            }
            r["leftOutOfReach"]=((int?)r["leftOutOfReach"]??0)+n0;SaveForest(r);
            Progress("left "+n0+" items out of reach around the tree at "+P(ForestPos(r))+": "+string.Join("; ",where));
        }
    }
}
