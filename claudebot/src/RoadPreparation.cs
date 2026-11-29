using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    // Surface road construction. The saved alignment/profile is chosen in roadplan.py;
    // every cut still uses the normal player's mining, tools, drops and safety checks.
    public partial class ClaudeBotSystem
    {
        List<BlockPos> RoadStrip(JObject o)
        {
            JArray path = o["path"] as JArray;
            if (path == null || path.Count != 2) throw new TaskFail("roadprep: two x,z endpoints required");
            var a = path[0] as JArray; var b = path[1] as JArray;
            if (a == null || b == null || a.Count != 2 || b.Count != 2) throw new TaskFail("roadprep: path=[[x,z],[x,z]]");
            double ax = (int)a[0]+.5, az = (int)a[1]+.5, bx = (int)b[0]+.5, bz = (int)b[1]+.5;
            double len = Math.Sqrt(Sq(bx-ax)+Sq(bz-az));
            int width = (int?)o["width"] ?? 2;
            if (len < .1 || len > 12 || width < 1 || width > 3) throw new TaskFail("roadprep: local section 1..12m, width 1..3");
            if (HorizDist(bot.ServerPos.XYZ,new Vec3d(ax,bot.ServerPos.Y,az)) > 24)
                throw new TaskFail("roadprep: approach the surveyed section first (within 24m)");
            int n = (int)Math.Ceiling(len/.5);
            var result = new List<BlockPos>(); var seen = new HashSet<long>();
            for (int k=0; k<=n; k++) for (int w=0; w<width; w++)
            {
                double t=(double)k/n, off=w-Math.Floor((width-1)/2.0);
                int x=(int)Math.Floor(ax+(bx-ax)*t-(bz-az)/len*off), z=(int)Math.Floor(az+(bz-az)*t+(bx-ax)/len*off);
                var p=new BlockPos(x,0,z,0);
                if (seen.Add(Key(p))) result.Add(p);
            }
            return result;
        }

        static bool RoadPaved(Block b) => b.Code != null && (b.Code.Path == "packeddirt" || b.Code.Path.StartsWith("stonepath"));
        // The natural ground a road cuts — what Клод's tunnel digs too (excavation.NATURAL): 15.10 19:59 the passage through
        // the plateau stopped at its first seam, «changed or protected block ore-flint-claystone».
        static bool RoadEarth(Block b)
        {
            string c=b.Code?.Path ?? "";
            return c.StartsWith("soil-") || c.StartsWith("forestfloor-") || c.StartsWith("rock-") || c.StartsWith("crackedrock-")
                || c.StartsWith("gravel-") || c.StartsWith("sand-") || c.StartsWith("ore-") || c.StartsWith("rawclay-")
                || c.StartsWith("peat-") || c.StartsWith("muddygravel");
        }
        static bool RoadBrush(Block b)
        {
            string c=b.Code?.Path ?? "";
            return b.BlockMaterial == EnumBlockMaterial.Leaves || c.StartsWith("tallgrass-") || c.StartsWith("fern-")
                || c.StartsWith("flower-") || c.StartsWith("loosestick-") || c.StartsWith("loosestones-")
                || c.StartsWith("looseflints-") || c.StartsWith("snowlayer-") || c.StartsWith("torch-basic-burnedout");
        }

        JObject RoadObservation(List<BlockPos> strip, JObject o)
        {
            var columns=new JArray(); JArray buildings=RoadBuildings();
            foreach (BlockPos p in strip)
            {
                int gy; char kind=Classify(p.X,p.Z,out gy);
                string blocked=null;
                if (gy<=1 || sapi.World.BlockAccessor.GetChunkAtBlockPos(new BlockPos(p.X,gy,p.Z,0))==null)
                    throw new TaskFail("roadprep: ground is not loaded; survey again after loading");
                // Snow-covered flowers and grass (a box of 1/8 under the snow) are no ground: the level goes by the soil
                // under them (15.10 road 607, sections 53–55 planned a block high over flowers — never «ready»: the floor
                // under that level was a flower the fill leaves and the cut never reaches).
                while (kind!='T' && gy>2 && RoadBrush(sapi.World.BlockAccessor.GetBlock(new BlockPos(p.X,gy,p.Z,0),BlockLayersAccess.Solid))
                       && sapi.World.BlockAccessor.GetBlock(new BlockPos(p.X,gy-1,p.Z,0),BlockLayersAccess.Solid).Id!=0) gy--;
                try { CheckRoadColumn(p.X,p.Z,buildings,kind,gy); }
                catch (TaskFail e) { blocked=e.Message; }
                int water=0;
                if (kind=='~' && roadVector)
                {
                    // A vector road fills shallow water under its line (and dams it by the cut): the ground is its bottom.
                    int bottom=gy;
                    while (bottom>2 && RoadWet(new BlockPos(p.X,bottom,p.Z,0))) bottom--;
                    water=gy-bottom;
                    if (water>3) blocked="water: a separate bridge plan is required"; else gy=bottom;
                }
                else if (kind=='~' || kind=='L') blocked="water: a separate bridge plan is required";
                Block ground=sapi.World.BlockAccessor.GetBlock(new BlockPos(p.X,gy,p.Z,0));
                // Surface only: no buried blocks or ore search are returned.
                var col=new JObject { ["x"]=p.X,["z"]=p.Z,["y"]=gy,["kind"]=kind.ToString(),
                    ["paved"]=RoadPaved(ground),["tree"]=kind=='T',["blocked"]=blocked };
                if (water>0) col["water"]=water;
                columns.Add(col);
            }
            return new JObject { ["mode"]="survey",["path"]=o["path"].DeepClone(),["width"]=(int?)o["width"] ?? 2,["columns"]=columns };
        }

        List<BlockPos> RoadProfile(JObject o, List<BlockPos> strip)
        {
            var a=o["profile"] as JArray;
            if (a==null || a.Count!=strip.Count) throw new TaskFail("roadprep: saved profile must cover the whole section");
            var allowed=new HashSet<long>(); foreach (BlockPos p in strip) allowed.Add(Key(p));
            var result=new List<BlockPos>(); var seen=new HashSet<long>();
            foreach (JArray c in a)
            {
                if (c.Count!=3) throw new TaskFail("roadprep: profile uses [x,roadY,z]");
                var p=new BlockPos((int)c[0],(int)c[1],(int)c[2],0);
                if (p.Y<3 || p.Y>=sapi.WorldManager.MapSizeY-4 || !allowed.Contains(Key(new BlockPos(p.X,0,p.Z,0))) || !seen.Add(Key(new BlockPos(p.X,0,p.Z,0))))
                    throw new TaskFail("roadprep: profile outside its approved corridor");
                result.Add(p);
            }
            foreach (BlockPos a1 in result) foreach (BlockPos b in result)
                if (Math.Abs(a1.X-b.X)<=1 && Math.Abs(a1.Z-b.Z)<=1 && Math.Abs(a1.Y-b.Y)>1)
                    throw new TaskFail("roadprep: profile has a step higher than one block");
            return result;
        }

        string RoadCutWhy(BlockPos p, int roadY, JArray buildings)
        {
            var ba=sapi.World.BlockAccessor; Block b=ba.GetBlock(p,BlockLayersAccess.Solid);
            if (b.Id==0) return null;
            // 14.10 road 607 by the western copper stood a day on a surface ruin: an ancient ruin's stones — its chiseled
            // «microblocks» too (they keep nothing) — are cut like rock on the way; its chests and vessels never.
            bool ruin=!RoadEarth(b) && !RoadBrush(b) && (ba.GetBlockEntity(p)==null || b.EntityClass=="MicroBlock")
                && InAncientRuin(p.X,p.Y,p.Z);
            if (!RoadEarth(b) && !RoadBrush(b) && !ruin)
                return "roadprep: changed or protected block "+b.Code+" at "+P(p);
            if (p.Y<roadY) return "roadprep: never cut below the saved formation";
            int gy; char kind=Classify(p.X,p.Z,out gy);
            try { CheckRoadColumn(p.X,p.Z,buildings,kind,gy); }
            catch (TaskFail e) { return e.Message; }
            string why=ruin ? WorkBlocked(p,null) : DigRefusal(p,b,null,null,null);
            if (why!=null) return why;
            // Natural surface cuts may not undermine even a natural overhang — but a tunnel's roof stays over its passage.
            bool tunnel=RoadTunnel(new BlockPos(p.X,roadY,p.Z,0),gy);
            for (int y=p.Y+1; y<=(tunnel ? roadY+3 : Math.Max(gy+1,roadY+3)); y++)
            {
                Block above=ba.GetBlock(new BlockPos(p.X,y,p.Z,0),BlockLayersAccess.Solid);
                // Snow, grass, leaves over it hold nothing up and come down with the cut (DigBlock wakes them, 13.10):
                // 15.10 road 607, section 40 — a gravel hill under snowlayer-3 stood «clear from the top first» at its
                // first column, the snow on top lying above the cut and never taken.
                // (In a passage a firm block over it stays up — the roof does; a loose one must go first.)
                if (above.Id!=0 && !RoadBrush(above) && (!tunnel || above.GetBehavior<BlockBehaviorUnstableFalling>()!=null))
                    return "roadprep: clear from the top first";
            }
            if (p.Y==roadY && !roadVector && !FullCube(ba.GetBlock(p.DownCopy(),BlockLayersAccess.Solid))) return "roadprep: formation has no solid floor";
            int free=0; for (int i=0;i<bag.Count;i++) if (bag[i].Empty) free++;
            if (free<2) return "roadprep: keep two free bag slots for recovered material";
            // 13.10 23:3x the player: «пока что просто отмени этот отказ, починим завтра, копать они должны». Brush holds
            // nothing up and its removal wakes no neighbour, so it skips the slope guard; on earth, a loose block left
            // unsupported nearby (gravel hanging over a cave by road 607, section 10) no longer stops the cut — a hole
            // it may leave in the road bed is filled (RoadFillFloor). Until the slope guard is reworked.
            if (RoadBrush(b)) return MineBodyRisk();
            string hazard=MineHazard(p,true);
            if (hazard=="mine: remove loose overhang from the top first" || hazard=="mine: widen the upper bench first; sideways slide") hazard=null;
            // A vector road dams the water by its cut with the fill first (RoadFillColumns): no blocks for it yet — fetch them.
            if (roadVector && hazard=="mine: unsafe fluid boundary") hazard="roadprep: water by the cut at "+P(p)+"; bring soil or cobblestone to fill it";
            return MineBodyRisk() ?? hazard;
        }

        // What fills a hole in the road bed: soil, then cobblestone from the bag; gravel or sand only on a firm bed.
        string RoadFill(BlockPos floor)
        {
            var ba=sapi.World.BlockAccessor;
            bool firm=FullCube(ba.GetBlock(floor.DownCopy(),BlockLayersAccess.Solid));
            foreach (string prefix in new[] { "soil-", "cobblestone-", "gravel-", "sand-" })
            {
                if ((prefix=="gravel-" || prefix=="sand-") && !firm) continue;
                for (int i=0;i<bag.Count;i++)
                {
                    if (bag[i].Empty || bag[i].Itemstack.Block==null) continue;
                    string code=bag[i].Itemstack.Collectible.Code.Path;
                    if (code.StartsWith(prefix)) return code;
                }
            }
            return null;
        }

        // A hole under the road (13.10: «а если там будет яма — закладывать её»): the floor under each road
        // cell that is air (or a plant, snow) gets a block from the bag before the cut goes on; built things are left.
        IEnumerable<object> RoadFillFloor(List<BlockPos> profile)
        {
            var ba=sapi.World.BlockAccessor; var cells=new JArray();
            foreach (BlockPos p in profile)
            {
                var floor=p.DownCopy(); Block f=ba.GetBlock(floor,BlockLayersAccess.Solid);
                if (FullCube(f) || ba.GetBlock(floor,BlockLayersAccess.Fluid).Id!=0) continue;
                if (f.Id!=0 && f.Replaceable<6000 && !RoadBrush(f)) continue;      // a flower, snow, grass under it: filled over
                string code=RoadFill(floor);
                if (code==null) throw new TaskFail("roadprep: a hole in the road bed at "+P(floor)+"; bring soil or cobblestone to fill it");
                cells.Add(new JArray(floor.X,floor.Y,floor.Z,code));
            }
            if (cells.Count==0) yield break;
            foreach (object s in PlaceSkill(new JObject { ["cells"]=cells,["replace"]=true,["beside"]=true })) yield return s;
            bool added=false;
            foreach (JArray c in cells)
            {
                var at=new BlockPos((int)c[0],(int)c[1],(int)c[2],0); Block now=ba.GetBlock(at,BlockLayersAccess.Solid);
                if (now.Code!=null && now.Code.Path==(string)c[3]) added|=RoadFills().Add(at.X+","+at.Y+","+at.Z);
            }
            if (added) RoadFillsSave();
        }

        // ---- a vector road (roadplan.py vector_*): one straight line through the ground ----
        // 15.10: «дорога проложилась прямо поверх всего рельефа; хочу как векторную линию от деревни к шахте
        // напрямую сквозь препятствия, с раскопками и закладкой, как Клод тоннель». The order's vector=true.
        bool roadVector;
        // A street over the land (23.11.2026, roadplan.py smooth_profile): its gentle profile fills the dips as well as cuts
        // the bumps — the order's fill=true lays them from the ground up as a vector road does (RoadFillColumns).
        bool roadFillAll;

        // A tunnel column: ground six or more over the level and a firm roof over the 4-high passage (three cells: no gravel
        // or sand that would come down, no water, no air) — the passage alone is dug, the roof stays, as in Клод's tunnel.
        // 15.10 19:2x (the player: «есть план тоннеля, а нпс лезут копать сверху… механика раскопок должна быть
        // унифицированной», e142): wherever ground stands over the passage, only the passage is driven, as in Клод's
        // tunnel — from the road done, the roof kept (a loose one falls in and is dug in the passage). The open cut
        // dug from above (cover under 6 before) left trenches 4–6 deep on the plateau that caught the crew.
        bool RoadTunnel(BlockPos p, int gy) => roadVector && gy-p.Y>=4;

        // Water, or the ice over it in winter (lakeice: broken, it is water again).
        bool RoadWet(BlockPos q)
        {
            var ba=sapi.World.BlockAccessor;
            return ba.GetBlock(q,BlockLayersAccess.Fluid).Id!=0 || (ba.GetBlock(q,BlockLayersAccess.Solid).Code?.Path ?? "").StartsWith("lakeice");
        }

        // A cell the fill may take: air, water and its ice, snow, grass and other brush — never a built or a solid block.
        bool RoadOpen(BlockPos q)
        {
            Block b=sapi.World.BlockAccessor.GetBlock(q,BlockLayersAccess.Solid);
            return b.Id==0 || RoadBrush(b) || (b.Code?.Path ?? "").StartsWith("lakeice");
        }

        // Gravel or sand there would slide off sideways (BlockBehaviorUnstableFalling): a side open with its cell beneath open.
        bool RoadSlides(BlockPos c, HashSet<long> planned)
        {
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                var n=c.AddCopy(f); var nd=n.DownCopy();
                if (RoadOpen(n) && !planned.Contains(Key(n)) && RoadOpen(nd) && !planned.Contains(Key(nd))) return true;
            }
            return false;
        }

        // Under the line every cell from the ground (or the bottom of shallow water) up to the floor is filled, lowest first;
        // water by the corridor at the cut's height is dammed (filled) first, or the cut would let it in (road 607 by the pond
        // at 504981 507935: the passage 4 below its surface). Blocks from the bag: soil, cobblestone, then gravel or sand
        // where they cannot slide off. final: cells left for want of blocks are reported (roadplan.py FILL_SHORT: the worker
        // fetches more); else what the bag holds goes in and the cut goes on.
        IEnumerable<object> RoadFillColumns(List<BlockPos> profile, bool final)
        {
            var ba=sapi.World.BlockAccessor;
            var corridor=new HashSet<long>(); foreach (BlockPos p in profile) corridor.Add(Key(new BlockPos(p.X,0,p.Z,0)));
            var want=new List<BlockPos>(); var wanted=new HashSet<long>(); int dams=0;
            foreach (BlockPos p in profile)
            {
                var q=p.DownCopy(); int depth=0;
                while (RoadOpen(q))
                {
                    if (++depth>8) throw new TaskFail("roadprep: a dip deeper than 8 under the line at "+P(p.DownCopy())+"; it needs a bridge plan");
                    q=q.DownCopy();
                }
                for (int y=q.Y+1;y<p.Y;y++) { var c=new BlockPos(p.X,y,p.Z,0); if (wanted.Add(Key(c))) want.Add(c); }
                int gy; Classify(p.X,p.Z,out gy);
                int top=Math.Max(gy,p.Y+3)+1;
                // (Water dammed by a vector road's cut only; a street over the land keeps off water — its survey says so.)
                for (int y=p.Y;roadVector && y<=top;y++)
                {
                    var own=new BlockPos(p.X,y,p.Z,0);
                    if (RoadWet(own) && RoadOpen(own) && wanted.Add(Key(own))) { want.Add(own); dams++; }
                    for (int dx=-1;dx<=1;dx++) for (int dz=-1;dz<=1;dz++)
                    {
                        var n=new BlockPos(p.X+dx,y,p.Z+dz,0);
                        if ((dx==0 && dz==0) || corridor.Contains(Key(new BlockPos(n.X,0,n.Z,0)))) continue;
                        if (RoadWet(n) && RoadOpen(n) && wanted.Add(Key(n))) { want.Add(n); dams++; }
                    }
                }
            }
            if (dams>32) throw new TaskFail("water: a separate bridge plan is required (more than 32 cells of water by the line)");
            if (want.Count==0) yield break;
            want.Sort((a,b)=>a.Y.CompareTo(b.Y));
            var have=new Dictionary<string,int>();
            for (int i=0;i<bag.Count;i++)
            {
                if (bag[i].Empty || bag[i].Itemstack.Block==null) continue;
                string code=bag[i].Itemstack.Collectible.Code.Path;
                if (code.StartsWith("soil-") || code.StartsWith("cobblestone-") || code.StartsWith("gravel-") || code.StartsWith("sand-"))
                    have[code]=(have.ContainsKey(code) ? have[code] : 0)+bag[i].StackSize;
            }
            var planned=new HashSet<long>(); var cells=new JArray(); int left=0; BlockPos firstLeft=null;
            foreach (BlockPos c in want)
            {
                var under=c.DownCopy();
                string pick=null;
                if (planned.Contains(Key(under)) || !RoadOpen(under))
                    foreach (string pre in new[] { "soil-", "cobblestone-", "gravel-", "sand-" })
                    {
                        if ((pre=="gravel-" || pre=="sand-") && RoadSlides(c,planned)) continue;
                        foreach (var kv in have) if (kv.Value>0 && kv.Key.StartsWith(pre)) { pick=kv.Key; break; }
                        if (pick!=null) break;
                    }
                if (pick==null) { left++; if (firstLeft==null) firstLeft=c; continue; }
                have[pick]=have[pick]-1;
                planned.Add(Key(c));
                cells.Add(new JArray(c.X,c.Y,c.Z,pick,"fill"));
            }
            if (cells.Count>0)
            {
                foreach (object s in PlaceSkill(new JObject { ["cells"]=cells,["replace"]=true,["beside"]=true })) yield return s;
                bool added=false;
                foreach (JArray c in cells)
                {
                    var at=new BlockPos((int)c[0],(int)c[1],(int)c[2],0); Block now=ba.GetBlock(at,BlockLayersAccess.Solid);
                    if (now.Code==null || now.Code.Path!=(string)c[3]) continue;
                    roadFilled++;
                    // The game keeps water in its own layer under a block set there: a filled cell is dry ground.
                    if (ba.GetBlock(at,BlockLayersAccess.Fluid).Id!=0) { ba.SetBlock(0,at,BlockLayersAccess.Fluid); ba.MarkBlockDirty(at); }
                    added|=RoadFills().Add(at.X+","+at.Y+","+at.Z);
                }
                if (added) RoadFillsSave();
            }
            if (final && left>0)
                throw new TaskFail("roadprep: a hole in the road bed at "+P(firstLeft)+" ("+left+" blocks more); bring soil or cobblestone to fill it");
        }

        // The road's own fill: cobblestone laid in a hole under the passage is road bed, not someone's building (15.10, road
        // 607 sections 55–56: «road would cover built or cultivated ground cobblestone-shale» at the very cells Нарам had
        // filled). claudebots/road-fills.json keeps the cells across restarts; CheckRoadColumn (Infra.cs) lets them be.
        static HashSet<string> roadFills;
        static string RoadFillsPath { get { return Path.Combine(GamePaths.DataPath,"claudebots","road-fills.json"); } }

        static HashSet<string> RoadFills()
        {
            if (roadFills!=null) return roadFills;
            roadFills=new HashSet<string>();
            try
            {
                if (File.Exists(RoadFillsPath)) foreach (JToken t in JArray.Parse(File.ReadAllText(RoadFillsPath))) roadFills.Add((string)t);
            }
            catch (Exception) { }
            return roadFills;
        }

        void RoadFillsSave()
        {
            try
            {
                var all=new JArray(); foreach (string k in RoadFills()) all.Add(k);
                string tmp=RoadFillsPath+".tmp";
                File.WriteAllText(tmp,all.ToString(Formatting.None));
                File.Move(tmp,RoadFillsPath,true);
            }
            catch (Exception e) { sapi.Logger.Warning("[ClaudeBot] cannot write road-fills.json: "+e.Message); }
        }

        bool RoadOwnFill(int x, int y, int z) { return RoadFills().Contains(x+","+y+","+z); }

        // A drop resting in the corridor on a block the cut has yet to take (15.10 SB11: a column is cut top down, the top
        // cell's soil lies on the cell under it — 3.5 over the feet, out of SweepUp's reach — and every 4 blocks the grade
        // stopped «recover uncollected drops», a walk and a pickup each): it comes down with that block and is swept then.
        bool RoadPending(EntityItem item, List<BlockPos> profile)
        {
            int x=(int)Math.Floor(item.ServerPos.X), z=(int)Math.Floor(item.ServerPos.Z), y=(int)Math.Floor(item.ServerPos.Y-0.05);
            foreach (BlockPos p in profile)
            {
                if (p.X!=x || p.Z!=z) continue;
                var ba=sapi.World.BlockAccessor;
                if (y>=p.Y && ba.GetBlock(new BlockPos(x,y,z,0),BlockLayersAccess.Solid).Id!=0) return true;
                // A passage column not open for a body yet (the face of a tunnel: 15.10 20:50 Добрыня at 58 — stones on the
                // floor of the next column, under its top cells, «stuck on the way, 2.06 m left»): taken up when it is.
                if (roadVector && y<p.Y+3)
                    for (int up=p.Y;up<=p.Y+2;up++)
                        if (ba.GetBlock(new BlockPos(x,up,z,0),BlockLayersAccess.Solid).Id!=0 && !RoadBrush(ba.GetBlock(new BlockPos(x,up,z,0),BlockLayersAccess.Solid))) return true;
                return false;
            }
            return false;
        }

        // A layer of snow is no obstacle on a cleared formation: one walks through it (Standable), and in winter it
        // falls between the grade and the check (15.10 road 607, section 48: snowlayer-1/2 on the cobblestone fill — every
        // check «formation or headroom changed», graded again, 72 rounds, the cursor stood at 48 for 1.5 h).
        static bool RoadSnow(Block b) => b.Code != null && b.Code.Path.StartsWith("snowlayer-");

        bool RoadFormationReady(List<BlockPos> profile, bool paved=false)
        {
            var ba=sapi.World.BlockAccessor;
            foreach (BlockPos p in profile)
            {
                Block at=ba.GetBlock(p,BlockLayersAccess.Solid);
                if (!RoadPaved(at))
                {
                    if (paved || (at.Id!=0 && !RoadSnow(at)) || !FullCube(ba.GetBlock(p.DownCopy(),BlockLayersAccess.Solid))) return false;
                }
                for (int up=1;up<=3;up++)
                {
                    Block over=ba.GetBlock(p.UpCopy(up),BlockLayersAccess.Solid);
                    if (over.Id!=0 && !(up==1 && RoadPaved(at) && RoadSnow(over))) return false;
                }
                for (int up=-1;up<=3;up++) if (ba.GetBlock(p.AddCopy(0,up,0),BlockLayersAccess.Fluid).Id!=0) return false;
            }
            return true;
        }

        int roadFilled;     // blocks laid by this grade's fill (a vector road): progress too

        void RoadGradeReceipt(List<BlockPos> profile, int removed, string blocked=null)
        {
            job.Status="roadprep "+new JObject { ["mode"]="grade",["removed"]=removed,["filled"]=roadFilled,
                ["ready"]=blocked==null && RoadFormationReady(profile),["blocked"]=blocked }.ToString(Formatting.None);
        }

        bool RoadOutside(Vec3d at, List<BlockPos> profile)
        {
            foreach (BlockPos p in profile)
                if (Math.Abs(at.X-p.X-.5)<1.6 && Math.Abs(at.Z-p.Z-.5)<1.6) return false;
            return true;
        }

        IEnumerable<object> RoadStepAside(List<BlockPos> profile)
        {
            if (!RoadOutside(bot.ServerPos.XYZ,profile))
            {
                var options=new List<Vec3d>();BlockPos at=bot.ServerPos.AsBlockPos;
                for (int dx=-6;dx<=6;dx++) for (int dz=-6;dz<=6;dz++)
                {
                    int x=at.X+dx,z=at.Z+dz,gy;char kind=Classify(x,z,out gy);
                    var foot=new BlockPos(x,gy+1,z,0);var p=new Vec3d(x+.5,gy+1,z+.5);
                    if (Math.Abs(p.Y-bot.ServerPos.Y)>3 || kind=='~' || kind=='L' || !RoadOutside(p,profile)
                        || !Standable(foot) || Occupied(foot) || MineHazard(foot.DownCopy())!=null) continue;
                    options.Add(p);
                }
                options.Sort((a,b)=>a.DistanceTo(bot.ServerPos.XYZ).CompareTo(b.DistanceTo(bot.ServerPos.XYZ)));
                for (int i=0;i<Math.Min(3,options.Count) && !RoadOutside(bot.ServerPos.XYZ,profile);i++)
                {
                    IEnumerator<object> walk=WalkTo(options[i],.3,12).GetEnumerator();
                    while (true)
                    {
                        bool more;
                        try { more=walk.MoveNext(); }
                        catch (TaskFail) { break; }
                        if (!more) break;
                        yield return walk.Current;
                    }
                }
            }
            if (!RoadOutside(bot.ServerPos.XYZ,profile)) throw new TaskFail("roadprep: no safe standing space outside the work corridor");
            job.Status="roadprep "+new JObject { ["mode"]="aside",["ready"]=true }.ToString(Formatting.None);
        }

        IEnumerable<object> RoadPreparationSkill(JObject o)
        {
            NeedBot(); List<BlockPos> strip=RoadStrip(o); var ba=sapi.World.BlockAccessor;
            roadVector=BotDef.BoolArg(o["vector"],"vector") ?? false;
            roadFillAll=roadVector || (BotDef.BoolArg(o["fill"],"fill") ?? false);
            int x1=int.MaxValue,z1=int.MaxValue,x2=int.MinValue,z2=int.MinValue;
            foreach (BlockPos p in strip) { x1=Math.Min(x1,p.X-2);z1=Math.Min(z1,p.Z-2);x2=Math.Max(x2,p.X+2);z2=Math.Max(z2,p.Z+2); }
            for (int t=0;t<40 && LoadArea(x1,z1,x2,z2)>0;t++) yield return .25;
            if (LoadArea(x1,z1,x2,z2)>0) throw new TaskFail("roadprep: area is not loaded; try again later");
            string mode=(string)o["mode"] ?? "survey";
            if (mode=="survey") { job.Status="roadprep "+RoadObservation(strip,o).ToString(Formatting.None);yield break; }
            List<BlockPos> profile=RoadProfile(o,strip); JArray buildings=RoadBuildings();
            if (mode=="aside") { foreach (object s in RoadStepAside(profile)) yield return s;yield break; }
            foreach (BlockPos p in profile)
            {
                int gy; char kind=Classify(p.X,p.Z,out gy); CheckRoadColumn(p.X,p.Z,buildings,kind,gy);
                if (kind=='L' || (kind=='~' && !roadVector)) throw new TaskFail("roadprep: water needs a separate bridge plan");
                if (kind=='T' && !RoadTunnel(p,gy)) throw new TaskFail("roadprep: fell the tree first at "+p.X+","+p.Z);
                // A vector road over an old path below its line (15.10: the village's packed dirt at 116, the line at 117) —
                // the path is its floor; only a path over the line is kept from the cut.
                if (RoadPaved(ba.GetBlock(new BlockPos(p.X,gy,p.Z,0))) && gy!=p.Y && !(roadVector && gy<p.Y)) throw new TaskFail("roadprep: preserve existing road height");
                if (gy-p.Y>(roadVector ? 40 : 16)) throw new TaskFail("roadprep: deep cut needs an engineered terrace plan");
                // (The saved profile is cut-only: ground below it later is a hole, and the grade fills it — RoadFillFloor.)
                if (gy<p.Y-1 && mode!="grade" && !roadVector) throw new TaskFail("roadprep: low ground needs a supported fill or bridge plan");
                string why=WorkBlocked(p,null); if (why!=null) throw new TaskFail(why);
            }
            if (mode=="grade")
            {
                int removed=0; bool filledUp=false; roadFilled=0;
                // Remove exposed upper layers only, collecting every batch. The profile survives partial work.
                for (int round=0;round<24;round++)
                {
                    foreach (object s in (roadFillAll ? RoadFillColumns(profile,false) : RoadFillFloor(profile))) yield return s;
                    BlockPos pick=null; int roadY=0;double best=double.MaxValue;
                    foreach (BlockPos p in profile)
                    {
                        // A vector road's column over a dip is filled first: from the low ground the bot cannot reach what
                        // is over the line there (15.10 road 607, sections 28–29: leaves at 120 over ground at 113, «stuck»).
                        if (roadFillAll && RoadOpen(p.DownCopy())) continue;
                        int gy; Classify(p.X,p.Z,out gy);
                        bool tun=RoadTunnel(p,gy), loose=false;
                        for (int y=tun ? p.Y+3 : Math.Max(gy,p.Y+3);y>=p.Y;y--)
                        {
                            var q=new BlockPos(p.X,y,p.Z,0);Block b=ba.GetBlock(q,BlockLayersAccess.Solid);
                            if (b.Id==0 || (y==p.Y && RoadPaved(b))) continue;
                            // In a passage under a firm roof the face is dug as a player digs it, any cell one can see —
                            // not strictly from the top: where the line rises a block, the next column's top cell is behind
                            // the roof (15.10 20:30 Клод at 58: «can't see it from where I stand at 504998 122»). Nothing
                            // under a loose block before it (it would fall on the digger).
                            if (loose) break;
                            // Finish the exposed near column before reaching behind its wall. Each individual column
                            // is still strictly top down; visibility and falling-terrain guards remain mandatory.
                            // Not the block under the bot's own feet while another is to be had (15.10 road 607, Тихон on
                            // 504962 121 507936: the nearest was his footing — «someone stands on this block» ten times).
                            double score=MidOf(q).DistanceTo(bot.ServerPos.XYZ)+(CanHit(q) ? -10000 : InSight(q) ? -1000 : 0)
                                +(FeetOnBlock(q,bot.ServerPos.XYZ) ? 20000 : 0);
                            if (score<best) { pick=q;roadY=p.Y;best=score; }
                            if (!tun) break;
                            if (b.GetBehavior<BlockBehaviorUnstableFalling>()!=null) loose=true;
                        }
                    }
                    if (pick==null)
                    {
                        // The fill to the end (or for want of blocks a fetch: FILL_SHORT), then the cut over it goes on.
                        if (roadFillAll && !filledUp) { filledUp=true; foreach (object s in RoadFillColumns(profile,true)) yield return s; continue; }
                        break;
                    }
                    string why=RoadCutWhy(pick,roadY,buildings);
                    if (why!=null) { RoadGradeReceipt(profile,removed,why+" at "+P(pick));yield break; }
                    Block block=ba.GetBlock(pick); EnumTool? tool=ToolFor(block);
                    if (tool!=null && !Equip(st=>IsToolOf(st,tool.Value) && st.Collectible.GetRemainingDurability(st)>2))
                    { RoadGradeReceipt(profile,removed,"roadprep: need a carried "+tool.Value.ToString().ToLowerInvariant()+" with durability");yield break; }
                    var before=LyingAround(MidOf(pick),6);string[] outcome=new string[2];
                    foreach (var item in GroundItems(MidOf(pick),6,Matcher("all"))) if (RoadPending(item,profile)) before.Remove(item.EntityId);
                    var original=new HashSet<long>(before);
                    foreach (object s in DigBlock(pick,outcome,()=>RoadCutWhy(pick,roadY,buildings))) yield return s;
                    if (outcome[0]!=null || outcome[1]!=null) { RoadGradeReceipt(profile,removed,(outcome[1] ?? outcome[0])+" at "+P(pick));yield break; }
                    removed++;
                    foreach (object s in SweepUp(before,MidOf(pick),6,outcome)) yield return s;
                    if (outcome[1]!=null) { RoadGradeReceipt(profile,removed,outcome[1]);yield break; }
                    foreach (var item in GroundItems(MidOf(pick),6,Matcher("all")))
                        if (!original.Contains(item.EntityId) && !RoadPending(item,profile)) { RoadGradeReceipt(profile,removed,"roadprep: recover uncollected drops before further cutting");yield break; }
                }
                RoadGradeReceipt(profile,removed);
                yield break;
            }
            if (!RoadFormationReady(profile)) throw new TaskFail("roadprep: formation or headroom changed; inspect before proceeding");
            if (mode=="check")
            {
                JArray end=(JArray)((JArray)o["path"])[1]; BlockPos target=null;
                foreach (BlockPos p in profile) if (p.X==(int)end[0] && p.Z==(int)end[1]) target=p;
                if (target==null) throw new TaskFail("roadprep: endpoint missing");
                double feet=RoadPaved(ba.GetBlock(target)) ? target.Y+1 : target.Y;
                foreach (object s in WalkTo(new Vec3d(target.X+.5,feet,target.Z+.5),.5,45)) yield return s;
                job.Status="roadprep "+new JObject { ["mode"]="check",["ready"]=true,["end"]=new JArray(target.X,target.Y,target.Z) }.ToString(Formatting.None);
                yield break;
            }
            if (mode=="pave")
            {
                // The paving: packed earth, or a stone path (architect v2, 23.11.2026 — a village's main street of stone;
                // PathBlocks makes it of the stones carried, 4 a block, and soil).
                string what=(string)o["what"] ?? "packeddirt";
                if (what!="packeddirt" && what!="stonepath-free") throw new TaskFail("roadprep mode=pave what=packeddirt|stonepath-free");
                var cells=new JArray(); foreach (BlockPos p in profile) if (!RoadPaved(ba.GetBlock(p))) cells.Add(new JArray(p.X,p.Y,p.Z,what));
                // The graded road cells are air: PathBlocks can craft from recovered soil but cannot excavate new land.
                foreach (object s in PathBlocks(cells,what,new List<BlockPos>())) yield return s;
                if (cells.Count>0) foreach (object s in PlaceSkill(new JObject { ["cells"]=cells,["replace"]=false,["beside"]=true })) yield return s;
                string note=job.Status;
                job.Status="roadprep "+new JObject { ["mode"]="pave",["ready"]=RoadFormationReady(profile,true),["note"]=note }.ToString(Formatting.None);
                yield break;
            }
            throw new TaskFail("roadprep: mode survey|grade|aside|check|pave");
        }
    }
}
