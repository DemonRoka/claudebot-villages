using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Knapping stone tools as a player does: flint laid on firm ground (shift + right click with it), or a loose stone
    /// on loose stones of the same rock lying on the ground (the game wants that), becomes a knapping surface; the recipe
    /// is chosen and the stone chipped bit by bit, from the edge in, to the shape of a knife blade, an axe head, a shovel
    /// or hoe head, a spear head or an arrowhead (the game's knapping recipes). The piece goes into the bag; `craft` then
    /// puts it on a stick. The game's dialog and clicks need a player: the bot sets the surface's recipe and chips its
    /// voxels itself, with the knapping sound and the knapping arm.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly FieldInfo KnapRecipeId = typeof(BlockEntityKnappingSurface).GetField("selectedRecipeId", BindingFlags.NonPublic | BindingFlags.Instance);

        /// <summary>The game's knapping recipes (a generic List in the API, read as IList).</summary>
        System.Collections.IList KnapRecipes()
        {
            ModSystem reg = sapi.ModLoader.GetModSystem("Vintagestory.GameContent.RecipeRegistrySystem");
            FieldInfo f = reg == null ? null : reg.GetType().GetField("KnappingRecipes");
            return f == null ? null : f.GetValue(reg) as System.Collections.IList;
        }

        static bool Knappable(ItemStack st) =>
            st != null && (st.Collectible.Code.Path == "flint" || (st.Collectible.Attributes != null && st.Collectible.Attributes["knappable"].AsBool(false)));

        /// <summary>What a player calls the tool to the head the recipe makes: knife → knifeblade, axe → axehead...</summary>
        static string KnapPart(string what)
        {
            switch (what)
            {
                case "knife": return "knifeblade";
                case "axe": case "hatchet": return "axehead";
                case "shovel": return "shovelhead";
                case "hoe": return "hoehead";
                case "spear": return "spearhead";
                case "arrow": return "arrowhead";
                default: return what;
            }
        }

        KnappingRecipe KnapRecipeFor(string part, ItemStack stone, out string why)
        {
            why = null;
            System.Collections.IList all = KnapRecipes();
            if (all == null)
            {
                why = "the game's knapping recipes are out of reach";
                return null;
            }
            var known = new List<string>();
            foreach (object o in all)
            {
                var r = o as KnappingRecipe;
                if (r == null || !r.Enabled || r.Output == null || r.Output.ResolvedItemstack == null || r.Voxels == null) continue;
                string code = r.Output.ResolvedItemstack.Collectible.Code.Path;
                if (code != part && code.Split('-')[0] != part) continue;
                if (known.Count < 8 && !known.Contains(code)) known.Add(code);
                if (r.Ingredient == null || !r.Ingredient.SatisfiesAsIngredient(stone, false)) continue;
                return r;
            }
            why = known.Count == 0 ? "no knapping recipe makes " + part + " (knife, axe, shovel, hoe, spear, arrowhead)"
                : "no " + part + " can be knapped from " + CodeOf(stone) + " (there are: " + string.Join(", ", known.ToArray()) + ")";
            return null;
        }

        static bool KnapDone(BlockEntityKnappingSurface be, KnappingRecipe r)
        {
            for (int x = 0; x < 16; x++)
            {
                for (int z = 0; z < 16; z++)
                {
                    if (be.Voxels[x, z] != r.Voxels[x, 0, z]) return false;
                }
            }
            return true;
        }

        /// <summary>
        /// knap what=knife|axe|shovel|hoe|spear|arrowhead [stone=flint|chert|granite|andesite|basalt|obsidian|peridotite] [n=1]:
        /// stone tool heads; the stone comes from the bag, the ground or the chests within 16 m.
        /// </summary>
        IEnumerable<object> KnapSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string what = (string)o["what"] ?? (string)o["text"];
            if (string.IsNullOrEmpty(what)) throw new TaskFail("what to knap? what=knife, axe, shovel, hoe, spear, arrowhead");
            string part = KnapPart(what.Trim().ToLowerInvariant());
            string rock = ((string)o["stone"] ?? "").Trim().ToLowerInvariant();
            int times = Math.Max(1, Math.Min(16, (int?)o["n"] ?? 1));
            string forPlayer = ForPlayer(o);
            System.Func<ItemStack, bool> stoneMatch = st => Knappable(st)
                && (rock == "" || st.Collectible.Code.Path == rock || st.Collectible.Code.Path == "stone-" + rock);
            Block surface = sapi.World.GetBlock(new AssetLocation("game:knappingsurface"));
            if (surface == null) throw new TaskFail("the game has no knapping surface");
            int made = 0;
            var got = new Dictionary<string, int>();
            for (int round = 0; round < times; round++)
            {
                string done = made > 0 ? "knapped " + made + "; " : "";
                // A stone at hand (the bag, else gathered from the ground or the chests near). No rock named: flint first,
                // as a player takes it — it knaps on any firm ground (12.11 «Проба» e34: Ярополк with flint x2 and one
                // andesite stone; the bag's first knappable stone, the andesite, was taken and failed twice for want of
                // loose andesite stones near).
                System.Func<ItemStack, bool> flintMatch = st => st != null && st.Collectible.Code.Path == "flint";
                System.Func<System.Func<ItemStack, bool>, bool> carries = m => BagFind(m) >= 0 || (!bot.RightHandItemSlot.Empty && m(bot.RightHandItemSlot.Itemstack));
                if (rock == "" && !carries(flintMatch))
                {
                    var some = new int[1];
                    foreach (object s in GatherSome(flintMatch, 4, some)) yield return s;
                }
                if (!carries(stoneMatch))
                {
                    var some = new int[1];
                    foreach (object s in GatherSome(stoneMatch, 4, some)) yield return s;
                }
                System.Func<ItemStack, bool> use = rock == "" && carries(flintMatch) ? flintMatch : stoneMatch;
                ItemStack stone = !bot.RightHandItemSlot.Empty && use(bot.RightHandItemSlot.Itemstack) ? bot.RightHandItemSlot.Itemstack
                    : BagFind(use) >= 0 ? bag[BagFind(use)].Itemstack : null;
                if (stone == null)
                    throw new TaskFail(done + "I have no " + (rock == "" ? "flint or stone good for knapping (flint, chert, granite, andesite, basalt, obsidian, peridotite)" : rock)
                        + " in my bag, on the ground or in the chests within 16 m");
                string why;
                KnappingRecipe recipe = KnapRecipeFor(part, stone, out why);
                if (recipe == null) throw new TaskFail(done + why);
                string stoneCode = stone.Collectible.Code.ToShortString();
                // Where: flint on firm ground next to me; a stone on loose stones of its own rock, as the game wants.
                BlockPos spot = null;
                if (stone.Collectible.Code.Path == "flint") spot = GroundSpot(o, surface, forPlayer);
                else
                {
                    string rk = stone.Collectible.LastCodePart();
                    foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 24, 8, b => b.Code != null && b.FirstCodePart() == "loosestones" && b.FirstCodePart(1) == rk, 8))
                    {
                        if (WorkBlocked(p, forPlayer) == null)
                        {
                            spot = p;
                            break;
                        }
                    }
                    if (spot == null)
                    {
                        // None lying near: one stone laid on firm ground first, as a player shift-places it (ItemStone: a
                        // stone on firm ground becomes loosestones-<rock>-free), and the other knapped on it.
                        Block loose = sapi.World.GetBlock(stone.Collectible.CodeWithPath("loosestones-" + rk + "-free"))
                            ?? sapi.World.GetBlock(stone.Collectible.CodeWithPath("loosestones-" + stone.Collectible.LastCodePart(1) + "-" + rk + "-free"));
                        System.Func<ItemStack, bool> same = st => st != null && st.Collectible.Code.ToShortString() == stoneCode;
                        if (loose != null && CountCarried(same) < 2)
                        {
                            var more = new int[1];
                            foreach (object s in GatherSome(same, 1, more)) yield return s;
                        }
                        BlockPos lay = loose == null ? null : GroundSpot(o, loose, forPlayer);
                        int count = CountCarried(same);
                        if (loose == null || count < 2 || lay == null)
                            throw new TaskFail(done + "a " + rk + " stone is knapped on loose " + rk + " stones lying on the ground; there are none within 24 m"
                                + (loose == null ? "" : count < 2 ? ", and to lay one myself I need two " + rk + " stones (one laid on the ground, one knapped on it), I have " + count
                                    : ", and no free spot with firm ground next to me to lay one")
                                + "; flint knaps on any firm ground (whereis flint, or ask a neighbour for it)");
                        ItemStack laid = TakeOut(same, 1);
                        if (laid == null) throw new TaskFail(done + "the stone left my hands");
                        ba.SetBlock(loose.BlockId, lay);
                        ba.TriggerNeighbourBlockUpdate(lay);
                        if (loose.Sounds != null) sapi.World.PlaySoundAt(loose.Sounds.Place, lay, -0.5, null, 1f);
                        FaceTowards(new Vec3d(lay.X + 0.5, lay.Y, lay.Z + 0.5));
                        PlayAnim("interactstatic");
                        yield return 0.4;
                        StopAnim("interactstatic");
                        Progress("laid a " + rk + " stone on the ground at " + P(lay) + " to knap the other on");
                        spot = lay;
                    }
                }
                if (spot == null) throw new TaskFail(done + "no free spot with firm ground next to me to knap on");
                string blocked = WorkBlocked(spot, forPlayer);
                if (blocked != null) throw new TaskFail(done + blocked);
                foreach (object s in ReachFor(spot)) yield return s;
                // The stone onto the ground: a knapping surface with the first rough piece on it.
                ItemStack one = TakeOut(st => st.Collectible.Code.ToShortString() == stoneCode, 1);
                if (one == null) throw new TaskFail(done + "the stone left my hands");
                ba.SetBlock(surface.BlockId, spot);
                var be = ba.GetBlockEntity(spot) as BlockEntityKnappingSurface;
                if (be == null)
                {
                    ItemStack back = PutInBag(one);
                    if (back != null) sapi.World.SpawnItemEntity(back, new Vec3d(spot.X + 0.5, spot.Y + 0.3, spot.Z + 0.5));
                    throw new TaskFail(done + "could not start a knapping surface at " + P(spot));
                }
                one.StackSize = 1;
                be.BaseMaterial = one;
                be.CreateInitialWorkItem();
                KnapRecipeId.SetValue(be, recipe.RecipeId);
                be.MarkDirty(true);
                if (surface.Sounds != null) sapi.World.PlaySoundAt(surface.Sounds.Place, spot, -0.5, null, 1f);
                FaceTowards(new Vec3d(spot.X + 0.5, spot.Y, spot.Z + 0.5));
                string outCode = recipe.Output.ResolvedItemstack.Collectible.Code.ToShortString();
                Progress("knapping " + outCode + " from " + stoneCode + " at " + P(spot));
                // Chips from the edge in, a few at a blow.
                var chips = new List<int>();
                for (int x = 0; x < 16; x++)
                {
                    for (int z = 0; z < 16; z++)
                    {
                        if (be.Voxels[x, z] && !recipe.Voxels[x, 0, z]) chips.Add(x * 16 + z);
                    }
                }
                chips.Sort((a, b) => (Sq(b / 16 - 7.5) + Sq(b % 16 - 7.5)).CompareTo(Sq(a / 16 - 7.5) + Sq(a % 16 - 7.5)));
                PlayAnim("knap");
                for (int i = 0; i < chips.Count; i += 3)
                {
                    for (int j = i; j < Math.Min(i + 3, chips.Count); j++) be.Voxels[chips[j] / 16, chips[j] % 16] = false;
                    sapi.World.PlaySoundAt(new AssetLocation("game:sounds/player/knap" + (sapi.World.Rand.Next(2) + 1)), spot.X + 0.5, spot.Y + 0.1, spot.Z + 0.5, null, true, 12, 1);
                    ba.MarkBlockDirty(spot);
                    be.MarkDirty(true);
                    yield return 0.3;
                }
                StopAnim("knap");
                if (!KnapDone(be, recipe)) throw new TaskFail(done + "the stone at " + P(spot) + " does not match the recipe (someone touched it?)");
                // Done: the piece into the bag, the surface gone (as CheckIfFinished does for a player).
                ItemStack piece = recipe.Output.ResolvedItemstack.Clone();
                KnapRecipeId.SetValue(be, -1);
                ba.SetBlock(0, spot);
                PlayAnim("interactstatic");
                yield return 0.4;
                StopAnim("interactstatic");
                int n0;
                got.TryGetValue(outCode, out n0);
                got[outCode] = n0 + piece.StackSize;
                // A full bag: something bulky put down to take the head (MakeRoom), as a player would. 20.10 Тимофей:
                // the blade fell silently by a full bag, and the knife after it failed twice «not enough for knife».
                ItemStack rest = PutInBag(piece);
                if (rest != null && MakeRoom(st => st.Collectible == rest.Collectible)) rest = PutInBag(rest);
                if (rest != null)
                {
                    sapi.World.SpawnItemEntity(rest, new Vec3d(spot.X + 0.5, spot.Y + 0.3, spot.Z + 0.5));
                    Progress("my bag is full: " + CodeOf(rest) + " lies on the ground at " + P(spot));
                }
                made++;
            }
            var list = new List<string>();
            foreach (KeyValuePair<string, int> kv in got) list.Add(kv.Key + " x" + kv.Value);
            job.Status = "knapped " + string.Join(", ", list.ToArray()) + "; " + CarriedText() + " (craft what=knife|axe|shovel|hoe|spear puts a head on a stick)";
        }
    }
}
