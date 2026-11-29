using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// barrel: the game's barrel as a player works it (11.10, the steward's stores for the winter: brine of water and salt,
    /// vegetables pickled in it, sealed two weeks). The barrel's own recipes do the work (BlockEntityBarrel: an instant one
    /// such as brine happens as soon as it fits; a sealed one when its hours are over); the bot pours water from a bucket
    /// in its bag, puts things in, seals, looks, and takes out what is done.
    ///   barrel [pos=x,y,z | x= z=] [water=L] [put=code:n,code:n] [seal=true] [take=true]
    /// Without any of those: what is in it and what it would make.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        JObject BarrelReport(BlockEntityBarrel be, BlockPos pos)
        {
            var slots = new JArray();
            for (int i = 0; i < be.Inventory.Count; i++)
            {
                ItemSlot s = be.Inventory[i];
                if (s.Empty) continue;
                slots.Add(new JObject { ["slot"] = i, ["code"] = CodeOf(s).Replace("game:", ""), ["n"] = s.StackSize });
            }
            ItemSlot liquid = be.Inventory[1];
            var props = liquid.Empty ? null : BlockLiquidContainerBase.GetContainableProps(liquid.Itemstack);
            string code = liquid.Empty ? "" : CodeOf(liquid).Replace("game:", "");
            double litres = !liquid.Empty && code != "salt" && props != null && props.ItemsPerLitre > 0
                ? liquid.StackSize / props.ItemsPerLitre : 0;
            var recipe = be.CurrentRecipe;
            return new JObject { ["pos"] = new JArray(pos.X, pos.Y, pos.Z), ["slots"] = slots,
                ["content"] = code, ["litres"] = litres, ["sealed"] = be.Sealed,
                ["canSeal"] = be.CanSeal, ["hours"] = sapi.World.Calendar.TotalHours,
                ["hoursLeft"] = be.Sealed && recipe != null ? Math.Max(0, recipe.SealHours - (sapi.World.Calendar.TotalHours - be.SealedSinceTotalHours)) : 0,
                ["output"] = recipe?.Output?.ResolvedItemstack == null ? "" : CodeOf(recipe.Output.ResolvedItemstack).Replace("game:", "") };
        }

        string BarrelText(BlockEntityBarrel be)
        {
            ItemSlot a = be.Inventory[0], l = be.Inventory[1];
            var parts = new List<string>();
            parts.Add(a.Empty ? "nothing in it" : a.StackSize + " " + CodeOf(a));
            if (!l.Empty)
            {
                var props = BlockLiquidContainerBase.GetContainableProps(l.Itemstack);
                float litres = props != null && props.ItemsPerLitre > 0 ? l.StackSize / props.ItemsPerLitre : l.StackSize;
                parts.Add(Math.Round(litres, 1) + " L " + CodeOf(l));
            }
            BarrelRecipe rec = be.CurrentRecipe;
            if (be.Sealed && rec != null)
            {
                double left = rec.SealHours - (sapi.World.Calendar.TotalHours - be.SealedSinceTotalHours);
                parts.Add("sealed, " + (rec.Output != null && rec.Output.ResolvedItemstack != null ? CodeOf(rec.Output.ResolvedItemstack) : "?")
                    + " in " + Math.Max(0, Math.Round(left)) + " game hours");
            }
            else if (rec != null)
            {
                parts.Add("would make " + (rec.Output != null && rec.Output.ResolvedItemstack != null ? CodeOf(rec.Output.ResolvedItemstack) : "?")
                    + " sealed " + Math.Round(rec.SealHours) + " game hours (seal=true)");
            }
            else if (!a.Empty || !l.Empty) parts.Add("no recipe fits this mix");
            return string.Join(", ", parts.ToArray());
        }

        IEnumerable<object> BarrelSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos pos = null;
            if (o["pos"] != null || o["y"] != null)
            {
                Vec3d t = TargetOf(o);
                pos = new BlockPos((int)Math.Floor(t.X), (int)Math.Floor(t.Y), (int)Math.Floor(t.Z), 0);
            }
            else
            {
                Vec3d around = o["x"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
                double best = double.MaxValue;
                foreach (BlockPos p in FindBlocks(around, 16, 6, b => b is BlockBarrel, 32))
                {
                    double d = p.DistanceTo(new BlockPos((int)around.X, (int)around.Y, (int)around.Z, 0));
                    if (d < best)
                    {
                        best = d;
                        pos = p;
                    }
                }
            }
            if (pos == null || !(ba.GetBlockEntity(pos) is BlockEntityBarrel))
                throw new TaskFail("no barrel " + (pos != null ? "at " + P(pos) : "within 16 m") + " (a barrel: 4 planks and 4 sticks, craft it and build it)");
            string why = WorkBlocked(pos, ForPlayer(o));
            if (why != null) throw new TaskFail(why);
            foreach (object s in ReachToUse(pos)) yield return s;
            var be = ba.GetBlockEntity(pos) as BlockEntityBarrel;
            if (be == null) throw new TaskFail("the barrel at " + P(pos) + " is gone");
            FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.8, pos.Z + 0.5));
            var done = new List<string>();
            if (o["liquid"] != null)
            {
                if (be.Sealed) throw new TaskFail("the barrel is sealed: " + BarrelText(be));
                float litres = (float?)o["litres"] ?? 1;
                if (litres <= 0 || litres > be.CapacityLitres) throw new TaskFail("invalid liquid quantity");
                string code = ((string)o["liquid"]).TrimStart('=');
                PlayAnim("interactstatic");yield return .8;StopAnim("interactstatic");
                float poured = PourHeldLiquid((BlockLiquidContainerBase)ba.GetBlock(pos), pos, code, litres);
                if (poured + .0001f < litres) throw new TaskFail("poured " + poured + " L " + code + "; inspect remaining liquid before retrying");
                done.Add("poured " + poured + " L " + code);
            }
            // Dry salt can occupy the container-content slot. Recover it through
            // normal inventory transfer before making brine; never discard it.
            if ((bool?)o["recoverSalt"] ?? false)
            {
                if (be.Sealed) throw new TaskFail("the barrel is sealed: " + BarrelText(be));
                for (int i = 0; i < be.Inventory.Count; i++)
                {
                    ItemSlot slot = be.Inventory[i];
                    if (slot.Empty || CodeOf(slot).Replace("game:", "") != "salt") continue;
                    int before = slot.StackSize;
                    ItemStack left = PutInBag(slot.TakeOutWhole());
                    if (left != null) slot.Itemstack = left;
                    slot.MarkDirty();
                    done.Add("recovered " + (before - (left?.StackSize ?? 0)) + " salt");
                }
                SaveBag();
            }
            bool take = (bool?)o["take"] ?? false;
            if (take)
            {
                if (be.Sealed) throw new TaskFail("the barrel is sealed: " + BarrelText(be));
                ItemSlot a = be.Inventory[0];
                if (a.Empty) done.Add("nothing to take out");
                else
                {
                    PlayAnim("interactstatic");
                    yield return 0.6;
                    StopAnim("interactstatic");
                    string code = CodeOf(a);
                    int n = a.StackSize;
                    ItemStack rest = PutInBag(a.TakeOutWhole());
                    if (rest != null) a.Itemstack = rest;
                    a.MarkDirty();
                    done.Add("took " + (n - (rest == null ? 0 : rest.StackSize)) + " " + code);
                }
            }
            float water = (float?)o["water"] ?? 0;
            if (water > 0)
            {
                if (be.Sealed) throw new TaskFail("the barrel is sealed: " + BarrelText(be));
                ItemSlot l = be.Inventory[1];
                if (!l.Empty && CodeOf(l) != "game:waterportion" && CodeOf(l) != "waterportion")
                    throw new TaskFail("there is " + CodeOf(l) + " in the barrel, not water");
                float poured = 0;
                for (int i = 0; i < bag.Count && poured < water - 0.01f; i++)
                {
                    float have = WaterIn(bag[i].Itemstack);
                    if (have <= 0) continue;
                    var lc = (BlockLiquidContainerBase)bag[i].Itemstack.Collectible;
                    int room = be.CapacityLitres * 100 - (l.Empty ? 0 : l.StackSize);
                    int items = (int)Math.Min(room, Math.Min(have, water - poured) * 100);
                    if (items <= 0) break;
                    PlayAnim("interactstatic");
                    yield return 0.8;
                    StopAnim("interactstatic");
                    ItemStack portion = lc.TryTakeContent(bag[i].Itemstack, items);
                    bag[i].MarkDirty();
                    if (portion == null) continue;
                    int moved = new DummySlot(portion).TryPutInto(sapi.World, l, portion.StackSize);
                    poured += moved / 100f;
                    l.MarkDirty();
                }
                SaveBag();
                if (poured <= 0) throw new TaskFail("no water in my bag's bucket or jug (water what=woodbucket fills one)");
                done.Add("poured " + Math.Round(poured, 1) + " L of water");
                yield return 0.3;
            }
            string put = (string)o["put"];
            if (!string.IsNullOrEmpty(put))
            {
                if (be.Sealed) throw new TaskFail("the barrel is sealed: " + BarrelText(be));
                ItemSlot a = be.Inventory[0];
                foreach (string part in put.Split(','))
                {
                    string[] cn = part.Trim().Split(':');
                    if (cn[0].Length == 0) continue;
                    int want = cn.Length > 1 && cn[1] != "all" ? Math.Max(1, int.Parse(cn[1])) : int.MaxValue;
                    System.Func<ItemStack, bool> m = Matcher(cn[0]);
                    int moved = 0;
                    for (int i = 0; i < bag.Count && moved < want; i++)
                    {
                        if (bag[i].Empty || !m(bag[i].Itemstack)) continue;
                        if (!a.Empty && !a.Itemstack.Equals(sapi.World, bag[i].Itemstack, GlobalConstants.IgnoredStackAttributes)) continue;
                        moved += bag[i].TryPutInto(sapi.World, a, Math.Min(want - moved, bag[i].StackSize));
                        bag[i].MarkDirty();
                    }
                    a.MarkDirty();
                    if (moved > 0)
                    {
                        PlayAnim("interactstatic");
                        yield return 0.5;
                        StopAnim("interactstatic");
                        done.Add("put " + moved + " " + cn[0]);
                    }
                    else done.Add("put no " + cn[0] + (a.Empty ? " (none in my bag)" : " (it holds " + CodeOf(a) + ")"));
                }
                SaveBag();
                yield return 0.5;                   // an instant recipe (brine) happens on the barrel's own check
            }
            be = ba.GetBlockEntity(pos) as BlockEntityBarrel;
            if ((bool?)o["seal"] ?? false)
            {
                if (be.Sealed) done.Add("sealed already");
                else if (!be.CanSeal) throw new TaskFail("nothing to seal for: " + BarrelText(be) + (done.Count > 0 ? " (" + string.Join("; ", done.ToArray()) + ")" : ""));
                else
                {
                    PlayAnim("interactstatic");
                    yield return 0.6;
                    StopAnim("interactstatic");
                    be.SealBarrel();
                    done.Add("sealed");
                }
            }
            be.MarkDirty(true);
            StoreLookClose(pos);                // it stood over the barrel and saw into it: that is its look (StoreLooks.cs)
            job.Status = "barrel at " + P(pos) + ": " + (done.Count > 0 ? string.Join("; ", done.ToArray()) + "; " : "") + BarrelText(be) + "; " + CarriedText()
                + "\nbarrelstate " + BarrelReport(be, pos).ToString(Newtonsoft.Json.Formatting.None);
        }
    }
}
