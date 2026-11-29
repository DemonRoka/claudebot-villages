using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class StoreCensus
    {
        // Installed equipment is a separate catalogue, never free stock for crafting or dismantling.
        readonly Dictionary<string, List<BlockPos>> objectChunks = new Dictionary<string, List<BlockPos>>();
        readonly Dictionary<int, string> objectKinds = new Dictionary<int, string>();
        bool objectsReady;

        static bool Begins(string code, params string[] prefixes)
        {
            foreach (string p in prefixes) if (code == p || code.StartsWith(p + "-")) return true;
            return false;
        }

        static string ObjectKind(string c)
        {
            if (Begins(c,"toolrack","groundstorage","shelf","displaycase","armorstand","moldrack")) return "display";
            if (Begins(c,"bucket","woodbucket","barrel","bowl","jug","crock","claypot","crucible")) return "vessel";
            if (Begins(c,"chest","labeledchest","trunk","crate","storagevessel","stationarybasket")) return "storage";
            if (Begins(c,"anvil","anvilpart","forge","bellows","quern","oven","firepit","bloomery","bloomerybase","helvehammerbase",
                "helvehammer","pulverizer","pulverizerframe","sawmill","workbench","clayoven","pitkiln",
                "ingotmold","toolmold","curdbundle","cheesecurd","cheesecloth","fruitpress","verticalboiler","boiler","condenser",
                "stonecoffinsection","cokeovendoor","coalpile","charcoalpit")) return "work";
            if (Begins(c,"windmillrotor","axle","woodenaxle","woodenaxlehub","gearbox","angledgears","clutch","brake","transmission",
                "helvehammerangledgears","largegear","pulverizertoggle","pulverizerpounder","mppulverizertop","waterwheel")) return "mechanism";
            if (Begins(c,"trough","henbox","skep","barrelrack","baskettrap","animaltrap","fishtrap")) return "husbandry";
            if (Begins(c,"bed","chair","table","stool","bench","sign","signpost","bookshelf","chandelier",
                "lantern","oillamp","torch","candle","flowerpot","planter","carpet","mat")) return "household";
            if (Begins(c,"door","trapdoor","ladder","wattlegate","woodenfencegate","roughhewnfencegate",
                "bamboogate","statictranslocator","teleporter")) return "access";
            return null;
        }

        List<BlockPos> ObjectCells(IWorldChunk ch, int cx, int cy, int cz)
        {
            string key = cx + "," + cy + "," + cz;
            if (objectChunks.TryGetValue(key, out List<BlockPos> cached)) return cached;
            if (!objectsReady)
            {
                foreach (Block b in sapi.World.Blocks)
                {
                    string kind = b?.Code == null ? null : ObjectKind(b.Code.Path);
                    if (kind != null) objectKinds[b.BlockId] = kind;
                }
                objectsReady = true;
            }
            var cells = new List<BlockPos>();
            ch.Unpack_ReadOnly();
            var data = ch.Data;
            bool any = false;
            if (data != null) foreach (int id in objectKinds.Keys) if (data.ContainsBlock(id)) { any = true; break; }
            if (any)
            {
                int cs = GlobalConstants.ChunkSize;
                for (int i = 0; i < data.Length; i++) if (objectKinds.ContainsKey(data[i]))
                    cells.Add(new BlockPos(cx*cs+i%cs, cy*cs+i/(cs*cs), cz*cs+(i/cs)%cs, 0));
            }
            objectChunks[key] = cells;
            return cells;
        }

        void AddObjectStack(JArray contents, ItemStack stack, int slot)
        {
            if (stack == null) return;
            var item = new JObject { ["code"] = stack.Collectible.Code.ToShortString(), ["n"] = stack.StackSize, ["slot"] = slot };
            var vessel = stack.Collectible as BlockLiquidContainerBase;
            if (vessel != null)
            {
                ItemStack liquid = vessel.GetContent(stack);
                item["liquid"] = liquid?.Collectible.Code.ToShortString();
                item["litres"] = Math.Round(vessel.GetCurrentLitres(stack), 3);
            }
            contents.Add(item);
        }

        JObject ObjectInfo(BlockPos p)
        {
            var ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
            if (!objectKinds.TryGetValue(b.BlockId, out string kind)) return null;
            BlockEntity be = ba.GetBlockEntity(p);
            JObject store = be == null ? null : Store(be);
            var o = new JObject { ["pos"] = new JArray(p.X,p.Y,p.Z), ["block"] = b.Code.ToShortString(),
                ["kind"] = kind, ["seen"] = Math.Round(Now(),1), ["use"] = "inspect" };
            var contents = new JArray();
            if(b.Attributes?["pieFormingSurface"].AsBool(false)==true)
                o["worktop"]=ba.GetBlock(p.UpCopy()).Code.Path;
            IInventory inv = be is BlockEntityToolrack rack ? rack.inventory : (be as BlockEntityContainer)?.Inventory;
            if (inv != null)
            {
                int free = 0;
                for (int i=0; i<inv.Count; i++)
                {
                    if (inv[i] == null || inv[i].Empty) { free++; continue; }
                    AddObjectStack(contents, inv[i].Itemstack, i);
                }
                o["slots"] = inv.Count; o["free"] = free;
            }
            if (be is BlockEntityAnvil anvil) AddObjectStack(contents, anvil.WorkItemStack, 0);
            if (inv == null && be is BlockEntityForge forge) AddObjectStack(contents, forge.WorkItemSlot.Itemstack, 0);
            // 15.10 the chain planner (workprocess.py): what a mold holds (a cast cooling or hard in it) and whether a pit
            // kiln burns — so a cast is taken out, not poured over, and a kiln gone out in the rain is lit again.
            if (be is BlockEntityToolMold tm)
                o["mold"] = new JArray(new JObject { ["units"] = tm.FillLevel, ["metal"] = tm.MetalContent?.Collectible.Code.ToShortString(),
                    ["hard"] = tm.MetalContent != null && tm.IsHardened, ["full"] = tm.MetalContent != null && tm.IsFull, ["broken"] = tm.Shattered });
            if (be is BlockEntityIngotMold im)
            {
                var sides = new JArray(new JObject { ["units"] = im.FillLevelLeft, ["metal"] = im.ContentsLeft?.Collectible.Code.ToShortString(),
                    ["hard"] = im.ContentsLeft != null && im.IsHardenedLeft, ["full"] = im.ContentsLeft != null && im.IsFullLeft, ["broken"] = im.ShatteredLeft });
                if (im.QuantityMolds >= 2)
                    sides.Add(new JObject { ["units"] = im.FillLevelRight, ["metal"] = im.ContentsRight?.Collectible.Code.ToShortString(),
                        ["hard"] = im.ContentsRight != null && im.IsHardenedRight, ["full"] = im.ContentsRight != null && im.IsFullRight, ["broken"] = im.ShatteredRight });
                o["mold"] = sides;
            }
            if (be is BlockEntityPitKiln pk)
            {
                o["lit"] = pk.Lit;
                if (pk.Lit) o["hoursLeft"] = Math.Round(Math.Max(0, pk.BurningUntilTotalHours - sapi.World.Calendar.TotalHours), 2);
            }
            if (store != null && !b.Code.Path.StartsWith("pitkiln"))
            {
                o["storageKind"] = store["kind"];
                o["use"] = "take"; // Items held there; the installed block itself is not offered as a crafting supply.
            }
            else if (kind == "work" || kind == "mechanism") o["use"] = "work";
            if (be is BlockEntityBarrel barrel) { o["sealed"] = barrel.Sealed; o["capacityLitres"] = barrel.CapacityLitres; }
            if (b is BlockLiquidContainerBase liquidBlock)
            {
                ItemStack liquid = liquidBlock.GetContent(p);
                o["liquid"] = liquid?.Collectible.Code.ToShortString();
                o["litres"] = Math.Round(liquidBlock.GetCurrentLitres(p),3);
                o["capacityLitres"] = liquidBlock.CapacityLitres;
            }
            o["contents"] = contents;
            return o;
        }

        void KeepObjects(JObject place, List<JObject> objects, HashSet<string> seen)
        {
            if (!areas.TryGetValue((string)place["key"], out JObject prev) || !(prev["objects"] is JArray old)) return;
            int cs = GlobalConstants.ChunkSize;
            foreach (JObject obj in old)
            {
                if (!(obj["pos"] is JArray p) || p.Count != 3) continue;
                int x=(int)p[0], y=(int)p[1], z=(int)p[2];
                string key=x+","+y+","+z;
                if (seen.Contains(key) || !missingChunks.Contains(FloorDiv(x,cs)+","+FloorDiv(y,cs)+","+FloorDiv(z,cs))) continue;
                var copy=(JObject)obj.DeepClone();
                copy["stale"]=true;
                objects.Add(copy); seen.Add(key);
            }
        }
    }
}
