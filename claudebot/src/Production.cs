using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;
using Vintagestory.GameContent.Mechanics;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        const BindingFlags ProductionFlags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
        static object ProductionRead(object obj, string name)
        {
            return obj.GetType().GetField(name, ProductionFlags)?.GetValue(obj)
                ?? obj.GetType().GetProperty(name, ProductionFlags)?.GetValue(obj);
        }
        static void ProductionWrite(object obj, string name, object value)
        {
            var field = obj.GetType().GetField(name, ProductionFlags);
            if (field == null) throw new TaskFail("game API changed: " + name);
            field.SetValue(obj, value);
        }
        static object ProductionCall(object obj, string name, params object[] args)
        {
            var method = obj.GetType().GetMethod(name, ProductionFlags);
            if (method == null) throw new TaskFail("game API changed: " + name);
            return method.Invoke(obj, args);
        }

        string ProductionFile => Path.ChangeExtension(statePath, ".production.json");
        void SaveProduction(JObject record)
        {
            WorkFileWritten();      // the state reads it afresh (State.cs Known)
            string temp = ProductionFile + ".tmp";
            File.WriteAllText(temp, record.ToString());
            for(int attempt=0;;attempt++)
            {
                try
                {
                    if(File.Exists(ProductionFile)) File.Replace(temp,ProductionFile,null);
                    else File.Move(temp,ProductionFile);
                    break;
                }
                catch(IOException) when(attempt<5) { System.Threading.Thread.Sleep(20*(attempt+1)); }
                catch(UnauthorizedAccessException) when(attempt<5) { System.Threading.Thread.Sleep(20*(attempt+1)); }
            }
            SaveBag();
        }
        ItemSlot ProductionItem(string code, int n = 1)
        {
            foreach (ItemSlot slot in ProductionSlots())
                if (!slot.Empty && slot.Itemstack.Collectible.Code.Path == code && slot.StackSize >= n) return slot;
            throw new TaskFail("need " + code + " x" + n + " in my inventory");
        }
        void ProductionTake(ItemSlot from)
        {
            if (from.Empty) return;
            ItemStack rest = PutInBag(from.TakeOutWhole());
            if (rest != null) from.Itemstack = rest;
            from.MarkDirty();SaveBag();
            if (rest != null) throw new TaskFail("my bag is full; output remains at the station");
        }
        void ProductionLoad(ItemSlot from, ItemSlot into, int n)
        {
            int moved = from.TryPutInto(sapi.World, into, n);
            from.MarkDirty();into.MarkDirty();SaveBag();
            if (moved != n) throw new TaskFail("station accepted " + moved + " of " + n + "; inspect partial loading");
        }
        BlockPos ProductionPos(JObject record) => new BlockPos((int)record["pos"][0], (int)record["pos"][1], (int)record["pos"][2], 0);

        IEnumerable<object> ProduceSkill(JObject o)
        {
            string recipeId = (string)o["recipe"], id = (string)o["processId"];
            if (string.IsNullOrEmpty(id) || id.Length > 160 || recipeId == null || !WorkRecipeCatalog.ProductionRecipes.TryGetValue(recipeId, out JObject recipe))
                throw new TaskFail("produce requires a current exported recipe and a durable processId");
            JObject record = File.Exists(ProductionFile) ? JObject.Parse(File.ReadAllText(ProductionFile)) : null;
            // An unfinished charcoal batch that never caught (its pile still firewood, no pit smouldering over it) is left,
            // not held against the next order: 07.11 «Железный Брод» №55 — the batch begun on the village's woodpile by the
            // store (№51) kept every new charcoal of Мирослав's anvil «unfinished production … resume that order», and a
            // resume would have taken the woodpile again. Its place is forgotten with it (sites).
            if (record != null && (string)record["id"] != id && (string)record["phase"] != "done" && (string)record["kind"] == "charcoal")
            {
                BlockPos was = ProductionPos(record);
                var oba = sapi.World.BlockAccessor;
                if (IsFirewoodPile(oba, was) && !(oba.GetBlockEntity(was.UpCopy()) is BlockEntityCharcoalPit))
                {
                    Progress("the unfinished charcoal at " + P(was) + " never caught: left (the firewood stays where it lies)");
                    (record["sites"] as JObject)?.Remove("charcoal");
                    record["phase"] = "done";
                    record["abandoned"] = true;
                    SaveProduction(record);
                }
            }
            if (record != null && (string)record["id"] != id && (string)record["phase"] != "done")
                throw new TaskFail("unfinished production " + (string)record["id"] + "; resume that order before starting another", "busy");
            if (record == null || (string)record["id"] != id)
            {
                if (!(o["pos"] is JArray pos) || pos.Count != 3) throw new TaskFail("produce needs a verified station position");
                var sites=(JObject)record?["sites"]?.DeepClone() ?? new JObject();
                record = new JObject { ["id"] = id, ["recipe"] = recipeId, ["kind"] = recipe["kind"], ["output"] = recipe["output"],
                    ["pos"] = pos.DeepClone(), ["phase"] = "new", ["sites"]=sites, ["started"] = sapi.World.Calendar.TotalHours };
                if((string)recipe["kind"]=="bloomery" || (string)recipe["kind"]=="charcoal") sites[(string)recipe["kind"]]=pos.DeepClone();
                SaveProduction(record);
            }
            if ((string)record["recipe"] != recipeId) throw new TaskFail("production recipe changed; inspect saved process");
            if ((string)record["phase"] != "done")
            {
                BlockPos pos = ProductionPos(record);
                for (int i = 0; i < 40 && LoadArea(pos.X,pos.Z,pos.X,pos.Z)>0; i++) yield return .25;
                IronAccess(pos,o);
                if((string)recipe["kind"]=="charcoal" && sapi.World.BlockAccessor.GetBlock(pos).Id!=0)
                {
                    // A charcoal pit is closed all round (its gaps filled — №57): it is reached from above, at the topmost
                    // block of its cover over the pile, and opened from there by the batch's own steps (08.11 «Брод» №62:
                    // «no place to stand where I see the groundstorage at …» after the second batch smouldered).
                    var cba=sapi.World.BlockAccessor;
                    BlockPos top=pos.UpCopy();
                    while(top.Y<pos.Y+3 && cba.GetBlock(top.UpCopy()).Id!=0) top=top.UpCopy();
                    foreach (object s in ReachToUse(cba.GetBlock(top).Id==0 ? pos : top)) yield return s;
                }
                else if((string)recipe["kind"]!="cement")
                    foreach (object s in ReachToUse(sapi.World.BlockAccessor.GetBlock(pos).Id==0 ? pos.DownCopy() : pos)) yield return s;
                IEnumerable<object> process;
                switch ((string)recipe["kind"])
                {
                    case "pulverize": process = ProductionPulverize(recipe, record);break;
                    case "press": process = ProductionPress(recipe, record);break;
                    case "distill": process = ProductionDistill(recipe, record);break;
                    case "bloomery": process = ProductionBloom(recipe, record);break;
                    case "coke": process = ProductionCoke(recipe, record);break;
                    case "cement": process = ProductionCement(recipe, record);break;
                    case "curds": process = ProductionCurds(recipe, record);break;
                    case "ripen": process = ProductionRipen(recipe, record);break;
                    case "meal": process = ProductionMeal(recipe, record);break;
                    case "pie": process = ProductionPie(recipe, record);break;
                    case "weld": process = ProductionWeld(recipe, record);break;
                    case "charcoal": process = ProductionCharcoal(recipe, record);break;
                    case "helve": process = ProductionHelve(recipe,record);break;
                    default: throw new TaskFail("production executor unavailable: " + (string)recipe["kind"]);
                }
                bool burns = false;
                try
                {
                    foreach (object s in process) yield return s;
                    // A charcoal pit smouldering, a bloomery smelting: it goes by itself, the resident is free meanwhile
                    // (15.11 parked.py; works.json tells when it is done) — the batch stays «working», this order ends.
                    burns = (bool?)record["burns"] ?? false;
                    record.Remove("burns");
                    if (!burns) { record["phase"] = "done"; SaveProduction(record); }
                }
                finally
                {
                    record["status"]=job?.Status;
                    record["updated"]=sapi.World.Calendar.TotalHours;
                    SaveProduction(record);
                }
                if (burns)
                {
                    job.Status = "production waits " + id + "; " + job.Status + "; produce again resumes it when it is done; " + CarriedText();
                    yield break;
                }
            }
            job.Status = "production done " + id + "; " + (string)recipe["output"] + "; " + CarriedText();
        }

        IEnumerable<object> ProductionHelve(JObject recipe,JObject record)
        {
            if((string)record["phase"]=="collecting")
            {
                foreach(object step in PickupSkill("="+(string)recipe["output"],8)) yield return step;
                if(CountCarried(Matcher("="+(string)recipe["output"])) <= ((int?)record["outputBefore"] ?? 0))
                    throw new TaskFail("finished helve output not recovered; inspect nearby residents and ground. Saved batch waits for collection; another input will not be consumed");
                yield break;
            }
            foreach(object step in HelveSkill(new JObject{["pos"]=record["pos"].DeepClone(),["input"]=recipe["input"],["output"]=recipe["output"]},record)) yield return step;
        }

        IEnumerable<object> ProductionPulverize(JObject recipe, JObject record)
        {
            BlockPos pos = ProductionPos(record);
            var machine = sapi.World.BlockAccessor.GetBlockEntity(pos) as BEPulverizer;
            if (machine == null || !machine.IsComplete) throw new TaskFail("pulverizer is missing its axle, pounders or caps");
            var drive = machine.GetBehavior<BEBehaviorMPBase>();
            if (drive?.Network == null || Math.Abs(drive.Network.Speed) < .001) throw new TaskFail("pulverizer has no mechanical power");
            int side = machine.CapMetalTierL >= (int)recipe["tier"] ? 0 : machine.CapMetalTierR >= (int)recipe["tier"] ? 1 : -1;
            if (side < 0) throw new TaskFail("pulverizer caps are too soft for " + (string)recipe["input"]);
            if ((string)record["phase"] == "new")
            {
                if (!machine.Inventory[0].Empty || !machine.Inventory[1].Empty) throw new TaskFail("pulverizer is occupied", "busy");
                ItemSlot input = ProductionItem((string)recipe["input"]);
                PlayAnim("interactstatic");yield return .8;StopAnim("interactstatic");
                // Journal intent before mutating. An interruption in this narrow
                // transfer boundary is reviewed, never silently loaded twice.
                record["phase"] = "loading";record["side"] = side;SaveProduction(record);
                ProductionLoad(input, machine.Inventory[side], 1);machine.MarkDirty(true);
                record["phase"] = "working";SaveProduction(record);
            }
            if ((string)record["phase"] == "loading") throw new TaskFail("uncertain pulverizer transfer; inspect the station before recovery");
            side = (int)record["side"];
            while (!machine.Inventory[side].Empty)
            {
                if (sapi.World.BlockAccessor.GetBlockEntity(pos) != machine) throw new TaskFail("pulverizer was removed");
                if (drive.Network == null || Math.Abs(drive.Network.Speed) < .001) throw new TaskFail("pulverizer stopped; input stays inside");
                Progress("pulverizing " + (string)recipe["input"] + " at " + P(pos));yield return 2.0;
            }
            foreach (object s in PickupSkill("=" + (string)recipe["output"], 5)) yield return s;
        }
    }
}
