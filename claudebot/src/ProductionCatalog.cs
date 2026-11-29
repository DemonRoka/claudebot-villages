using System;
using System.Collections;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class WorkRecipeCatalog
    {
        internal static readonly Dictionary<string,JObject> ProductionRecipes = new Dictionary<string,JObject>();

        static JObject ProductionNeed(string code, double n, bool tool = false, bool liquid = false)
        {
            var row = new JObject { ["options"] = new JArray(code), ["n"] = n, ["tool"] = tool, ["wear"] = 0 };
            if (liquid) row["litres"] = true;
            return row;
        }
        static JObject ProductionRow(string kind, string input, string output, double quantity, double used, string station, bool liquid = false)
        {
            return new JObject { ["kind"] = kind, ["input"] = input, ["output"] = output, ["quantity"] = quantity,
                ["station"] = station, ["liquid"] = liquid, ["needs"] = new JArray(ProductionNeed(input, used)) };
        }
        static void AddProduction(JArray recipes, HashSet<string> seen, JObject row)
        {
            Add(recipes, seen, row);
            if (row["id"] != null) ProductionRecipes[(string)row["id"]] = row;
        }

        static void ExportProduction(ICoreServerAPI api, IEnumerable collectibles, JArray recipes, HashSet<string> seen)
        {
            ProductionRecipes.Clear();
            foreach (CollectibleObject c in collectibles)
            {
                if (c?.Code == null || c.Code.Domain != "game") continue;
                string code = c.Code.Path;
                foreach(var transition in c.TransitionableProps ?? new TransitionableProperties[0])
                {
                    if(transition.Type!=EnumTransitionType.Ripen || transition.TransitionedStack?.ResolvedItemstack==null) continue;
                    var row=ProductionRow("ripen",code,transition.TransitionedStack.ResolvedItemstack.Collectible.Code.Path,
                        transition.TransitionRatio,1,"shelf");
                    row["hours"]=transition.FreshHours.avg+transition.TransitionHours.avg;AddProduction(recipes,seen,row);
                }
                var crush = c.CrushingProps;
                if (crush?.CrushedStack?.ResolvedItemstack != null && crush.Quantity.avg > 0)
                {
                    var row = ProductionRow("pulverize", code, crush.CrushedStack.ResolvedItemstack.Collectible.Code.Path,
                        Math.Max(.01, crush.Quantity.avg), 1, "pulverizerframe");
                    row["tier"] = crush.HardnessTier;row["variableYield"] = true;
                    AddProduction(recipes, seen, row);
                }
                if (c.Attributes == null) continue;
                if (c.Attributes["juiceableProperties"].Exists)
                {
                    var juice = c.Attributes["juiceableProperties"].AsObject<JuiceableProperties>();
                    if (juice?.LitresPerItem > 0 && juice.LiquidStack.Resolve(api.World, "production juice") && juice.PressedStack.Resolve(api.World, "production mash"))
                    {
                        // The screw cannot reach a nearly empty basket. Load a
                        // full regular charge, within the native 10 litre capacity.
                        int batch = Math.Max(1, (int)(10 / juice.LitresPerItem.Value));
                        var row = ProductionRow("press", code, juice.LiquidStack.ResolvedItemstack.Collectible.Code.Path,
                            batch * juice.LitresPerItem.Value, batch, "fruitpress", true);
                        ((JArray)row["needs"]).Add(ProductionNeed("woodbucket", 1, true));
                        AddProduction(recipes, seen, row);
                    }
                }
                if (c.Attributes["distillationProps"].Exists)
                {
                    var props = c.Attributes["distillationProps"].AsObject<DistillationProps>();
                    if (props?.Ratio > 0 && props.DistilledStack.Resolve(api.World, "production distillate"))
                    {
                        var row = ProductionRow("distill", code, props.DistilledStack.ResolvedItemstack.Collectible.Code.Path,
                            10 * props.Ratio * (BlockLiquidContainerBase.GetContainableProps(new ItemStack(c))?.ItemsPerLitre ?? 100)
                            / (BlockLiquidContainerBase.GetContainableProps(props.DistilledStack.ResolvedItemstack)?.ItemsPerLitre ?? 100), 10, "verticalboiler", true);
                        ((JObject)row["needs"][0])["litres"] = true;
                        ((JArray)row["needs"]).Add(ProductionNeed("woodbucket", 3, true));
                        ((JArray)row["needs"]).Add(ProductionNeed("waterportion", 1, false, true));
                        ((JArray)row["needs"]).Add(ProductionNeed("firewood", 4));
                        ((JArray)row["needs"]).Add(ProductionNeed("drygrass", 1));
                        ((JArray)row["needs"]).Add(ProductionNeed("firestarter", 1, true));
                        AddProduction(recipes, seen, row);
                    }
                }
                float rate = c.Attributes["cokeConversionRate"].AsFloat(0);
                if (rate > 0)
                {
                    var row=ProductionRow("coke", code, "coke", Math.Floor(16 * rate), 16, "cokeovendoor");
                    ((JArray)row["needs"]).Add(ProductionNeed("firestarter",1,true));AddProduction(recipes,seen,row);
                }
                if (c.Attributes["carburizableProps"]["carburizedOutput"].Exists)
                {
                    var output = c.Attributes["carburizableProps"]["carburizedOutput"].AsObject<JsonItemStack>();
                    if (output != null && output.Resolve(api.World, "production carburizing"))
                    {
                        var row = ProductionRow("cement", code, output.ResolvedItemstack.Collectible.Code.Path, 16, 16, "stonecoffinsection");
                        ((JArray)row["needs"]).Add(ProductionNeed("charcoal", 216));
                        ((JArray)row["needs"]).Add(ProductionNeed("firestarter",1,true));
                        ((JArray)row["needs"]).Add(ProductionNeed("tongs",1,true));
                        row["fuelReserve"] = 176;
                        AddProduction(recipes, seen, row);
                    }
                }
                var cp = c.CombustibleProps;
                if (cp?.SmeltedStack?.ResolvedItemstack != null && cp.MeltingPoint >= 1000 && cp.MeltingPoint < 1500
                    && (cp.SmeltedStack.ResolvedItemstack.Collectible.Code.Path == "ironbloom" || cp.SmeltedStack.ResolvedItemstack.Collectible.Code.Path.StartsWith("glass-")))
                {
                    var row = ProductionRow("bloomery", code, cp.SmeltedStack.ResolvedItemstack.Collectible.Code.Path,
                        cp.SmeltedStack.ResolvedItemstack.StackSize, cp.SmeltedRatio, "bloomerybase");
                    ((JArray)row["needs"]).Add(ProductionNeed("burnedbrick-fire",12));
                    ((JArray)row["needs"]).Add(ProductionNeed("charcoal", 1));
                    ((JArray)row["needs"]).Add(ProductionNeed("tongs", 1, true));
                    ((JArray)row["needs"]).Add(ProductionNeed("firestarter", 1, true));
                    AddProduction(recipes, seen, row);
                }
            }
            var curds=ProductionRow("curds","cottagecheeseportion","rawcheese-salted",1,25,"barrel");
            curds["needs"][0]["litres"]=true;
            ((JArray)curds["needs"]).Add(ProductionNeed("linen-normal-down",1,true));
            ((JArray)curds["needs"]).Add(ProductionNeed("stick",1,true));
            ((JArray)curds["needs"]).Add(ProductionNeed("salt",5));AddProduction(recipes,seen,curds);
            foreach(string input in new[]{"ironbloom","ingot-blistersteel"})
            {
                var row=ProductionRow("helve",input,input=="ironbloom"?"ingot-iron":"ingot-steel",1,1,"helvehammerbase");
                ((JArray)row["needs"]).Add(ProductionNeed("charcoal",4));
                ((JArray)row["needs"]).Add(ProductionNeed("firestarter",1,true));
                ((JArray)row["needs"]).Add(ProductionNeed("tongs",1,true));AddProduction(recipes,seen,row);
            }
            var plates=new List<JObject>();
            foreach(JObject r in recipes)
                if((string)r["kind"]=="smith" && ((string)r["output"]).StartsWith("metalplate-"))
                {
                    var row=(JObject)r.DeepClone();row.Remove("id");row["kind"]="helve";row["station"]="helvehammerbase";
                    row["input"]=row["needs"][0]["options"][0];
                    ((JArray)row["needs"]).Add(ProductionNeed("charcoal",4));
                    ((JArray)row["needs"]).Add(ProductionNeed("firestarter",1,true));
                    ((JArray)row["needs"]).Add(ProductionNeed("tongs",1,true));plates.Add(row);
                }
            foreach(var row in plates) AddProduction(recipes,seen,row);
            ExportProductionFood(api,collectibles,recipes,seen);
            foreach(string metal in new[]{"iron","meteoriciron","steel"})
            {
                var row=ProductionRow("weld","anvilpart-base-"+metal,"anvil-"+metal,1,1,"forge");row["metal"]=metal;
                ((JArray)row["needs"]).Add(ProductionNeed("anvilpart-top-"+metal,1));
                ((JArray)row["needs"]).Add(ProductionNeed("powder-borax",1));
                ((JArray)row["needs"]).Add(ProductionNeed("charcoal",8));
                ((JArray)row["needs"]).Add(ProductionNeed("tongs",1,true));
                ((JArray)row["needs"]).Add(ProductionNeed("firestarter",1,true));
                var hammers=new JArray();foreach(CollectibleObject c in collectibles) if(c?.Tool==EnumTool.Hammer && c.Code.Domain=="game") hammers.Add(c.Code.Path);
                ((JArray)row["needs"]).Add(new JObject{["options"]=hammers,["n"]=1,["tool"]=true});AddProduction(recipes,seen,row);
            }
            var charcoal=ProductionRow("charcoal","firewood","charcoal",4,36,"groundstorage");charcoal["variableYield"]=true;
            ((JArray)charcoal["needs"]).Add(ProductionNeed("drygrass",1));
            ((JArray)charcoal["needs"]).Add(ProductionNeed("soil-medium-none",1));
            ((JArray)charcoal["needs"]).Add(ProductionNeed("firestarter",1,true));AddProduction(recipes,seen,charcoal);
        }

        static void ExportProductionFood(ICoreServerAPI api,IEnumerable collectibles,JArray recipes,HashSet<string> seen)
        {
            var foods=new List<CollectibleObject>();var doughs=new List<string>();var fills=new List<string>();
            var pots=new List<BlockCookingContainer>();
            foreach(CollectibleObject c in collectibles)
            {
                if(c?.Code==null || c.Code.Domain!="game") continue;
                if(c is BlockCookingContainer pot) pots.Add(pot);
                if(c.NutritionProps!=null) foods.Add(c);
                string part=c.Attributes?["inPieProperties"]["partType"].AsString();
                if(part=="Crust") doughs.Add(c.Code.Path);
                if(part=="Filling") fills.Add(c.Code.Path);
            }
            foreach(var pot in pots)
            {
                string cooked=pot.Code.Path.Replace("-fired","-cooked");
                if(cooked==pot.Code.Path || api.World.GetBlock(new AssetLocation(cooked))==null) continue;
                foreach(var food in foods)
                {
                    var stacks=new[]{new ItemStack(food),new ItemStack(food),null,null};
                    var matched=pot.GetMatchingCookingRecipe(api.World,stacks,out int portions);
                    if(matched==null || portions!=1) continue;
                    var row=ProductionRow("meal",food.Code.Path,cooked,1,2,"firepit");
                    row["slots"]=new JArray(food.Code.Path,food.Code.Path);row["mealRecipe"]=matched.Code;
                    row["pot"]=pot.Code.Path;
                    ((JArray)row["needs"]).Add(ProductionNeed(pot.Code.Path,1));
                    ((JArray)row["needs"]).Add(ProductionNeed("firewood",8));
                    ((JArray)row["needs"]).Add(ProductionNeed("firestarter",1,true));AddProduction(recipes,seen,row);
                }
            }
            if(doughs.Count>0)
                foreach(string fill in fills)
                {
                    var row=ProductionRow("pie",fill,"pie-perfect",1,8,"table");
                    row["needs"]=new JArray(ProductionNeed(fill,8),new JObject{["options"]=new JArray(doughs),["n"]=4,["tool"]=false},
                        ProductionNeed("firewood",10),ProductionNeed("firestarter",1,true));AddProduction(recipes,seen,row);
                }
        }
    }
}
