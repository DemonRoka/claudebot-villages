using System;
using System.Collections.Generic;
using System.Collections;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // Read-only checks use fresh sample stacks, never inventories or world blocks.
        ItemStack KitchenSample(string code, int count = 1)
        {
            var location = new AssetLocation((code ?? "").TrimStart('='));
            CollectibleObject c = sapi.World.GetItem(location) ?? (CollectibleObject)sapi.World.GetBlock(location);
            if (c == null || c.Code.Path == "air") throw new TaskFail("Unknown ingredient: " + code + "; use an exact item code");
            return new ItemStack(c, count);
        }

        JObject CheckMeal(JObject o)
        {
            var codes = o["slots"] as JArray;
            int servings = (int?)o["servings"] ?? 1;
            if (codes == null || codes.Count < 1 || codes.Count > 4 || servings < 1 || servings > 6)
                throw new TaskFail("Use slots=[exact-code,...], 1..4 slots, servings=1..6; each slot contains servings items");
            var pot = KitchenSample((string)o["pot"] ?? "claypot-blue-fired").Collectible as BlockCookingContainer;
            if (pot == null) throw new TaskFail("Not a cooking pot");
            var stacks = new ItemStack[4];
            for (int i=0;i<codes.Count;i++) stacks[i] = KitchenSample((string)codes[i], servings);
            var recipe = pot.GetMatchingCookingRecipe(sapi.World, stacks, out int count);
            bool valid = recipe != null && count == servings;
            return new JObject { ["valid"]=valid, ["recipe"]=recipe?.Code, ["servings"]=count,
                ["slots"]=codes.DeepClone(), ["itemsPerSlot"]=servings,
                ["reason"]=valid ? "Recipe matches the game's cooking rules" : "No cooking recipe matches this combination. Edible ingredients are not automatically a meal; required ingredient groups, slot counts and equal servings must match. Use meal recipes=true for available recipes." };
        }

        JObject CheckPie(List<string> fills, string dough = "dough-spelt", bool top = true)
        {
            var crust = KitchenSample(dough, 2);
            if (!PiePart(crust,"Crust")) throw new TaskFail("Not pie dough: " + dough);
            var accepted = new List<ItemStack>();
            foreach (string code in fills)
            {
                var next = KitchenSample(code,2);
                var props = next.ItemAttributes?["inPieProperties"].AsObject<InPieProperties>();
                string reason = null;
                if (props == null || props.PartType != EnumPiePartType.Filling) reason="Item is not a pie filling: " + code;
                else if (accepted.Count > 0)
                {
                    // Same predicates as BlockEntityPie.TryAddIngredientFrom, including
                    // MixingCodes and AllowMixing from the installed game's item data.
                    bool same=true, category=true, mixing=true;
                    var common=new List<string>(props.MixingCodes ?? new string[0]);
                    ItemStack previous=next;
                    foreach(var part in accepted)
                    {
                        var p=part.ItemAttributes["inPieProperties"].AsObject<InPieProperties>();
                        same &= previous.Equals(sapi.World,part,GlobalConstants.IgnoredStackAttributes);
                        category &= BlockPie.FillingFoodCategory(previous)==BlockPie.FillingFoodCategory(part);
                        mixing &= p.AllowMixing;
                        common.RemoveAll(code=>Array.IndexOf(p.MixingCodes ?? new string[0],code)<0);previous=part;
                    }
                    if(!same && (!category && common.Count==0)) reason="Incompatible pie filling groups at place " + (accepted.Count+1) + ": " + code;
                    else if(!same && !mixing) reason="An earlier filling forbids mixing with other ingredients: " + code;
                }
                if(reason!=null) return new JObject{["valid"]=false,["reason"]=reason,["fills"]=new JArray(fills)};
                accepted.Add(next);
            }
            return new JObject{["valid"]=true,["fills"]=new JArray(fills),["itemsPerPlace"]=2,
                ["dough"]=dough,["doughCount"]=top?4:2,["bakeable"]=fills.Count==4,
                ["reason"]="Four filling places, two items each; form on a table, then bake in a clay oven. Top crust is optional."};
        }

        IEnumerable<object> KitchenRecipeList()
        {
            var rows=new JArray();
            foreach(CookingRecipe recipe in (IEnumerable)typeof(RecipeRegistrySystem).GetField("CookingRecipes").GetValue(sapi.ModLoader.GetModSystem<RecipeRegistrySystem>()))
            {
                var groups=new JArray();
                foreach(var ingredient in recipe.Ingredients)
                {
                    var examples=new JArray();
                    foreach(CollectibleObject c in (IEnumerable)typeof(IWorldAccessor).GetProperty("Collectibles").GetValue(sapi.World))
                        if(c?.Code!=null && ingredient.Matches(new ItemStack(c)) && examples.Count<12) examples.Add(c.Code.ToShortString());
                    groups.Add(new JObject{["code"]=ingredient.Code,["minSlots"]=ingredient.MinQuantity,["maxSlots"]=ingredient.MaxQuantity,["examples"]=examples});
                }
                rows.Add(new JObject{["recipe"]=recipe.Code,["groups"]=groups});
            }
            job.Status=new JObject{["recipes"]=rows,["note"]="Examples are not an exhaustive ingredient list. Check an exact mixture with meal check=true slots=[...] servings=N before cooking."}.ToString(Newtonsoft.Json.Formatting.None);
            yield break;
        }
    }
}
