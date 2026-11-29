using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    // Shared, read-only survey service. It never interrupts a body's current job.
    public class ZoneSurvey : ModSystem
    {
        ICoreServerAPI api;
        string root;
        JObject request;
        JArray cells;
        List<BlockPos> positions;
        int cursor;
        double started;
        // One block of each chunk the boxes touch, and how long the survey waits for those not loaded (19.10 Ремонтник_4:
        // after the server's restarts with nobody at the base, 3840 of the farm zone's cells stayed «unknown» — the scan was
        // never complete, and Аве's work waited for a full one from 20:57 on). As a player looks, the place is loaded first.
        List<BlockPos> chunkSamples;
        double loadUntil;
        const double LoadWait = 30;
        // Columns this survey had loaded and kept so (an unwatched column is unloaded again within seconds: the first try
        // read 17920 of 31744 cells «unknown» after loading them); let go when it is done, unless a bot holds one now.
        List<long> forced = new List<long>();
        MethodInfo releaseMethod;

        void Release()
        {
            if (forced.Count == 0) return;
            var bots = api.ModLoader.GetModSystem<BotManager>();
            try
            {
                if (releaseMethod == null)
                    releaseMethod = api.World.GetType().GetMethod("RemoveChunkColumnFromForceLoadedList",
                        BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
                foreach (long c in forced)
                    if (releaseMethod != null && (bots == null || !bots.Holds(c))) releaseMethod.Invoke(api.World, new object[] { c });
            }
            catch (Exception e) { api.Logger.Warning("[ClaudeBot] zone survey: cannot release a chunk column: " + e.Message); }
            forced.Clear();
        }
        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;
        public override void StartServerSide(ICoreServerAPI value)
        {
            api=value; root=Path.Combine(GamePaths.DataPath,"claudebots","zones");
            Directory.CreateDirectory(Path.Combine(root,"requests"));
            Directory.CreateDirectory(Path.Combine(root,"results"));
            api.Event.RegisterGameTickListener(TickWatch.Watched("zone survey",Tick),100);
        }
        static double Now() => DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()/1000d;
        static bool ValidId(string id)
        {
            if(id==null||id.Length!=32)return false;
            foreach(char c in id)if("0123456789abcdef".IndexOf(c)<0)return false;
            return true;
        }
        static object Member(object obj,string name)
        {
            if(obj==null)return null;
            const BindingFlags f=BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance;
            return obj.GetType().GetField(name,f)?.GetValue(obj) ?? obj.GetType().GetProperty(name,f)?.GetValue(obj);
        }
        void Begin(string path)
        {
            request=JObject.Parse(File.ReadAllText(path));
            string id=(string)request["requestId"];
            if(!ValidId(id))
                throw new Exception("invalid survey id");
            var boxes=request["boxes"] as JArray;
            if(boxes==null || boxes.Count<1 || boxes.Count>8)throw new Exception("1..8 boxes required");
            positions=new List<BlockPos>();var seen=new HashSet<string>();
            foreach(JArray b in boxes)
            {
                if(b.Count!=6)throw new Exception("box requires six coordinates");
                for(int i=0;i<6;i++)if(b[i].Type!=JTokenType.Integer)throw new Exception("integer coordinates required");
                int x0=(int)b[0], y0=(int)b[1], z0=(int)b[2], x1=(int)b[3], y1=(int)b[4], z1=(int)b[5];
                if(x0<0||z0<0||y0<1||x1>=api.WorldManager.MapSizeX||z1>=api.WorldManager.MapSizeZ||y1>=api.WorldManager.MapSizeY
                    ||x1<x0||y1<y0||z1<z0||x1-x0>127||y1-y0>127||z1-z0>127
                    ||(long)(x1-x0+1)*(y1-y0+1)*(z1-z0+1)>32768)throw new Exception("survey bounds invalid or too large");
                for(int y=y0;y<=y1;y++)for(int z=z0;z<=z1;z++)for(int x=x0;x<=x1;x++)
                    if(seen.Add(x+","+y+","+z))
                    {
                        positions.Add(new BlockPos(x,y,z,0));
                        if(positions.Count>32768)throw new Exception("survey exceeds 32768 cells");
                    }
            }
            cells=new JArray();cursor=0;started=Now();
            int cs=GlobalConstants.ChunkSize;var chunks=new HashSet<string>();var columns=new HashSet<long>();
            chunkSamples=new List<BlockPos>();loadUntil=0;
            foreach(var p in positions)
                if(chunks.Add((p.X/cs)+","+(p.Y/cs)+","+(p.Z/cs)))chunkSamples.Add(p);
            foreach(var p in chunkSamples)
            {
                if(api.World.BlockAccessor.GetChunkAtBlockPos(p)!=null)continue;
                int cx=p.X/cs,cz=p.Z/cs;long key=api.WorldManager.MapChunkIndex2D(cx,cz);
                if(columns.Add(key))
                {
                    api.WorldManager.LoadChunkColumnPriority(cx,cz,new ChunkLoadOptions{KeepLoaded=true});
                    forced.Add(key);
                }
                loadUntil=Now()+LoadWait;
            }
        }

        bool Loading()
        {
            if(loadUntil<=0||Now()>=loadUntil)return false;
            foreach(var p in chunkSamples)if(api.World.BlockAccessor.GetChunkAtBlockPos(p)==null)return true;
            return false;
        }
        JObject Read(BlockPos p)
        {
            var row=new JObject{["pos"]=new JArray(p.X,p.Y,p.Z)};
            var ba=api.World.BlockAccessor;
            if(ba.GetChunkAtBlockPos(p)==null){row["unknown"]=true;return row;}
            Block b=ba.GetBlock(p,BlockLayersAccess.Solid);Block liquid=ba.GetBlock(p,BlockLayersAccess.Fluid);
            row["code"]=b.Code.ToShortString();row["fluid"]=liquid.Code.ToShortString();
            var faces=new JArray();foreach(var f in BlockFacing.ALLFACES)faces.Add(b.GetLiquidBarrierHeightOnSide(f,p));
            row["barrier"]=faces;
            var cp=b.GetCombustibleProperties(api.World,null,p);
            var burning=b.GetInterface<ICombustible>(api.World,p);
            row["combustible"]=(cp!=null&&cp.BurnDuration>0)||(burning!=null&&burning.GetBurnDuration(api.World,p)>0);
            var collision=new JArray();var boxes=b.GetCollisionBoxes(ba,p);
            if(boxes!=null)foreach(var c in boxes)collision.Add(new JArray(c.X1,c.Y1,c.Z1,c.X2,c.Y2,c.Z2));
            row["collision"]=collision;
            var be=ba.GetBlockEntity(p);
            var door=b.GetBEBehavior<BEBehaviorDoor>(p);
            var trap=b.GetBEBehavior<BEBehaviorTrapDoor>(p);
            object portal=(object)door ?? trap;
            if(portal!=null)
            {
                row["portal"]=door!=null?"door":"hatch";
                row["open"]=Convert.ToBoolean(Member(portal,"Opened") ?? Member(portal,"opened") ?? false);
                var facing=Member(portal,"facingWhenClosed") as BlockFacing;
                if(facing!=null)row["closedFace"]=facing.Index;
                row["airtight"]=b.Attributes?["airtight"].AsBool(true) ?? true;
            }
            IInventory inv=(be as BlockEntityContainer)?.Inventory;
            if(inv!=null)
            {
                var contents=new JArray();
                for(int i=0;i<inv.Count;i++)if(inv[i]!=null&&!inv[i].Empty)
                    contents.Add(new JObject{["slot"]=i,["code"]=inv[i].Itemstack.Collectible.Code.ToShortString(),["n"]=inv[i].StackSize});
                row["contents"]=contents;
            }
            if(be is BlockEntityCharcoalPit pit)row["lit"]=pit.Lit;
            return row;
        }
        void Finish(string error=null)
        {
            string id=(string)request?["requestId"];
            if(ValidId(id))
            {
                var result=new JObject{["version"]=1,["world"]=api.World.SavegameIdentifier,["requestId"]=id,["zoneId"]=request["zoneId"],
                    ["revision"]=request["revision"],["started"]=started,["finished"]=Now(),
                    ["faces"]=new JArray("north","east","south","west","up","down"),
                    ["error"]=error,["cells"]=cells??new JArray()};
                var entities=new JArray();var seen=new HashSet<long>();
                if(error==null)foreach(JArray b in (JArray)request["boxes"])
                {
                    var center=new Vec3d(((int)b[0]+(int)b[3]+1)/2d,((int)b[1]+(int)b[4]+1)/2d,((int)b[2]+(int)b[5]+1)/2d);
                    double dx=(int)b[3]-(int)b[0]+1,dz=(int)b[5]-(int)b[2]+1;
                    foreach(var e in api.World.GetEntitiesAround(center,(float)(Math.Sqrt(dx*dx+dz*dz)/2+1),((int)b[4]-(int)b[1]+1)/2f+1))
                    {
                        var p=e.ServerPos;
                        if(p.X<(int)b[0]||p.X>=(int)b[3]+1||p.Y<(int)b[1]||p.Y>=(int)b[4]+1||p.Z<(int)b[2]||p.Z>=(int)b[5]+1||!seen.Add(e.EntityId))continue;
                        if(entities.Count>=256){result["entitiesTruncated"]=true;break;}
                        entities.Add(new JObject{["id"]=e.EntityId,["code"]=e.Code?.ToShortString(),["alive"]=e.Alive,["pos"]=new JArray(p.X,p.Y,p.Z)});
                    }
                }
                result["entities"]=entities;
                var crops=new JArray();
                foreach(var block in api.World.Blocks)
                {
                    string code=block.Code?.Path;
                    if(block.CropProps==null || code==null || !code.StartsWith("crop-") || !code.EndsWith("-1"))continue;
                    string crop=code.Substring(5,code.Length-7);
                    if(crop=="bellpepper" || api.World.GetItem(new AssetLocation(block.Code.Domain,"seeds-"+crop))==null)continue;
                    crops.Add(new JObject{["name"]=crop,["cold"]=block.CropProps.ColdDamageBelow,["heat"]=block.CropProps.HeatDamageAbove});
                }
                result["crops"]=crops;
                string path=Path.Combine(root,"results",id+".json");
                File.WriteAllText(path+".tmp",result.ToString(Newtonsoft.Json.Formatting.None));File.Move(path+".tmp",path,true);
            }
            Release();
            request=null;positions=null;cells=null;chunkSamples=null;loadUntil=0;
        }
        ClaudeBot.FolderWatch requestsIn;
        void Tick(float dt)
        {
            try
            {
                if(request==null)
                {
                    // looked at when something came into it (FolderWatch.cs; 28.11 stage Г), one request at a time
                    if(requestsIn==null)requestsIn=new ClaudeBot.FolderWatch(Path.Combine(root,"requests"));
                    if(!requestsIn.Due())return;
                    var files=Directory.GetFiles(Path.Combine(root,"requests"),"*.json");Array.Sort(files,StringComparer.Ordinal);
                    if(files.Length==0)return;
                    if(files.Length>1)requestsIn.Again();
                    string path=files[0];
                    try{Begin(path);}finally{File.Delete(path);}
                }
                if(cursor==0&&Loading())return;      // the chunks asked for come first; what never comes is «unknown» as before
                var watch=Stopwatch.StartNew();int n=0;
                while(cursor<positions.Count && watch.ElapsedMilliseconds<8 && n++<256)cells.Add(Read(positions[cursor++]));
                if(cursor==positions.Count)Finish();
            }
            catch(Exception e)
            {
                api.Logger.Warning("[ClaudeBot] zone survey: "+e.Message);Finish(e.Message);
            }
        }
    }
}
