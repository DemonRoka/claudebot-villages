using System;
using System.Collections;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;
using Vintagestory.GameContent.Mechanics;

namespace ClaudeBot
{
    /// <summary>
    /// The smith's work in the world, not on a grid (15.10: «нужно научиться делать и особые интерактивные рецепты
    /// типа соединения наковальни»; Михаил could not take a piece off the anvil — «наковальня не хранилище» — nor carry the
    /// anvil under the helve hammer — dig refused it twice and he gave up):
    ///   take pos=<anvil>                        the piece lying on an anvil into the bag, as a player takes it off;
    ///   relocate from= to=|forge=|helve= [side=] an empty anvil or bellows lifted and set down elsewhere (bellows facing
    ///                                           the forge next to it; to= or forge= the forge itself: a free cell beside it);
    ///   weldanvil [metal=] [at=] [forge=] [forge2=]  an iron/meteoric iron/steel anvil from its two smithed halves, as the
    ///                                           game has it (BlockEntityAnvilPart): the base hot (≥ 800 °C) set down,
    ///                                           powdered borax on it, the hot top on that, hammer blows while both glow.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>Someone other than this bot in the cell (it moves out of its own way: StepOff).</summary>
        bool OthersIn(BlockPos p)
        {
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
                if (pl.Entity != null && BodyIn(pl.Entity, p)) return true;
            foreach (Entity e in sapi.World.GetEntitiesAround(new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5), 2.5f, 3f, x => x is EntityAgent && x.Alive && x != bot))
                if (BodyIn(e, p)) return true;
            return false;
        }

        /// <summary>To a cell beside p (not p itself), the nearest to where the bot is: to set a block down at p.</summary>
        IEnumerable<object> StandBeside(BlockPos p)
        {
            Vec3d here = bot.ServerPos.XYZ;
            BlockPos best = null; double bestD = 1e9;
            for (int dx = -1; dx <= 1; dx++) for (int dz = -1; dz <= 1; dz++) for (int dy = -1; dy <= 1; dy++)
            {
                if (dx == 0 && dz == 0) continue;
                var c = p.AddCopy(dx, dy, dz);
                if (!Standable(c) || OthersIn(c)) continue;
                double d = here.DistanceTo(new Vec3d(c.X + 0.5, c.Y, c.Z + 0.5)) + (dx != 0 && dz != 0 ? 0.3 : 0) + (dy != 0 ? 3 : 0);
                if (d < bestD) { bestD = d; best = c; }
            }
            Vec3d mid = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
            if (best == null) { foreach (object s in WalkTo(mid, 2.2)) yield return s; }
            else foreach (object s in WalkTo(new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5), 0.15)) yield return s;
            foreach (object s in StepOff(p, null)) yield return s;
            FaceTowards(mid);
        }

        /// <summary>Out of the cell where a block is to stand: to a free neighbour, the nearest to `toward`.</summary>
        IEnumerable<object> StepOff(BlockPos p, Vec3d toward)
        {
            if (!BodyIn(bot, p)) yield break;
            BlockPos best = null; double bestD = 99;
            for (int dx = -1; dx <= 1; dx++) for (int dz = -1; dz <= 1; dz++) for (int dy = -1; dy <= 1; dy++)
            {
                if (dx == 0 && dz == 0) continue;
                var c = p.AddCopy(dx, dy, dz);
                if (!Standable(c)) continue;
                double d = (toward == null ? Math.Abs(dx) + Math.Abs(dz) : toward.DistanceTo(new Vec3d(c.X + 0.5, c.Y, c.Z + 0.5))) + (dy != 0 ? 3 : 0);
                if (d < bestD) { bestD = d; best = c; }
            }
            if (best == null) throw new TaskFail("I stand at " + P(p) + " and have nowhere to step aside");
            foreach (object s in WalkTo(new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5), 0.12)) yield return s;
            if (BodyIn(bot, p)) throw new TaskFail("could not step out of " + P(p));
        }

        static bool RelocatableStation(Block b) =>
            b != null && b.Code != null && (b.Code.Path.StartsWith("anvil-") || b.Code.Path.StartsWith("bellows-"));

        /// <summary>A piece with its recipe and heat, as a smith would name it: «workitem-iron (shaping anvilpart-top-iron) at 802 °C».</summary>
        string PieceText(ItemStack st)
        {
            if (st == null) return "nothing";
            string t = CodeOf(st);
            int rid = st.Attributes.GetInt("selectedRecipeId", -1);
            if (rid >= 0)
            {
                var reg = sapi.ModLoader.GetModSystem<RecipeRegistrySystem>();
                var all = reg == null ? null : typeof(RecipeRegistrySystem).GetField("SmithingRecipes")?.GetValue(reg) as IEnumerable;
                if (all != null)
                    foreach (object o in all)
                    {
                        var r = o as SmithingRecipe;
                        if (r != null && r.RecipeId == rid && r.Output?.ResolvedItemstack != null)
                        {
                            t += " (shaping " + r.Output.ResolvedItemstack.Collectible.Code.Path + ")";
                            break;
                        }
                    }
            }
            float temp = st.Collectible.GetTemperature(sapi.World, st);
            if (temp > 40) t += " at " + (int)temp + " °C";
            return t;
        }

        /// <summary>
        /// A half-forged piece in the state: what it is becoming and how hot (15.10 e138 Михаил looked for «заготовку
        /// верха» around while it lay in his bag as «workitem-iron»).
        /// </summary>
        void AddShaping(JObject j, ItemStack st)
        {
            try
            {
                if (st?.Attributes == null || !st.Attributes.HasAttribute("selectedRecipeId")) return;
                string text = PieceText(st);
                int k = text.IndexOf("(shaping ");
                if (k >= 0) j["shaping"] = text.Substring(k + 9, text.IndexOf(')', k) - k - 9);
                if (j["temp"] == null)
                {
                    float t = st.Collectible.GetTemperature(sapi.World, st);
                    if (t >= 100) j["temp"] = (int)t;
                }
            }
            catch (Exception) { }           // only words for the agent: never worth losing the state over
        }

        // ---- take pos=<anvil> ----

        IEnumerable<object> TakeFromAnvilSkill(JObject o, BlockPos p, string what)
        {
            IronAccess(p, o);
            var anvil = BlockEntityAt<BlockEntityAnvil>(p);
            if (anvil == null) throw new TaskFail("no anvil at " + P(p));
            if (anvil.WorkItemStack == null) { job.Status = "the anvil at " + P(p) + " holds nothing; " + CarriedText(); yield break; }
            ItemStack piece = anvil.WorkItemStack;
            if (what != null && what != "all" && !Matcher(what)(piece))
                throw new TaskFail("the anvil at " + P(p) + " holds " + PieceText(piece) + ", not " + what);
            foreach (object s in TakeOffAnvil(p, a => { })) yield return s;
            string text = PieceText(bot.RightHandItemSlot.Itemstack);
            Unequip();
            job.Status = "took " + text + " off the anvil at " + P(p) + " (it is in my bag); " + CarriedText();
        }

        // ---- relocate ----

        IEnumerable<object> RelocateSkill(JObject o)
        {
            var ba = sapi.World.BlockAccessor;
            BlockPos source = IronPos(o, "from"), dest;
            if (o["helve"] is JArray)
            {
                BlockPos hp = IronPos(o, "helve");
                var h = BlockEntityAt<BEHelveHammer>(hp);
                if (h == null) throw new TaskFail("no helve hammer base at " + P(hp));
                dest = hp.AddCopy(h.facing.Normali.X * 3, 0, h.facing.Normali.Z * 3);    // where the hammer falls
            }
            else dest = o["to"] is JArray ? IronPos(o, "to") : IronPos(o, "forge");
            Block sb = ba.GetBlock(source);
            if (!RelocatableStation(sb))
                throw new TaskFail(sb.Code?.ToShortString() + " at " + P(source) + " is no anvil or bellows: relocate moves only those");
            bool isAnvil = sb.Code.Path.StartsWith("anvil-");
            string kind = isAnvil ? "anvil" : "bellows";
            // To the forge itself (forge=, or to= naming the forge: 18.10 15:03 Михаил sent the bellows to=<the mill's forge>
            // and was told «forge takes the place»): a free cell beside it, the bellows' nose to the forge.
            string side = (string)o["side"];
            if (!(o["helve"] is JArray) && BlockEntityAt<BlockEntityForge>(dest) != null)
            {
                BlockPos forgeAt = dest;
                dest = BesideForge(forgeAt, source, isAnvil, o);
                if (dest == null) throw new TaskFail("no free cell on solid ground beside the forge at " + P(forgeAt) + " for the " + kind
                    + "; " + kind + " left where it was (to=x,y,z of a free cell)");
                if (!isAnvil) side = BlockFacing.FromNormal(new Vec3i(forgeAt.X - dest.X, 0, forgeAt.Z - dest.Z)).Code;
            }
            IronAccess(source, o); IronAccess(dest, o);
            if (source.Equals(dest)) { job.Status = sb.Code.ToShortString() + " already stands at " + P(dest); yield break; }
            if (isAnvil)
            {
                var a = BlockEntityAt<BlockEntityAnvil>(source);
                if (a?.WorkItemStack != null)
                    throw new TaskFail("the anvil holds " + PieceText(a.WorkItemStack) + ": take it off first (take pos=" + source.X + "," + source.Y + "," + source.Z + ") or finish it");
            }
            System.Func<string> destWhy = () =>
            {
                Block db = ba.GetBlock(dest);
                if (db.Id != 0 && db.Replaceable < 6000)
                    return (isAnvil && BlockEntityAt<BlockEntityAnvil>(dest) != null ? "an anvil already stands at " + P(dest) + " (move it away first)"
                        : db.Code.ToShortString() + " takes the place at " + P(dest));
                if (!FullCube(ba.GetBlock(dest.DownCopy(), BlockLayersAccess.Solid))) return "no solid ground under " + P(dest);
                if (OthersIn(dest)) return "someone stands at " + P(dest);
                return null;
            };
            string why = destWhy();
            if (why != null) throw new TaskFail(why + "; " + kind + " left where it was");
            // Bellows blow into the block they face: the forge beside the new place, unless a side is named.
            if (!isAnvil && side == null)
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                    if (BlockEntityAt<BlockEntityForge>(dest.AddCopy(f)) != null) { side = f.Code; break; }
            if (!isAnvil && side == null) side = sb.Variant["side"];
            if (!isAnvil && BlockFacing.FromCode(side) == null) throw new TaskFail("side=north|east|south|west");
            string prefix = isAnvil ? sb.Code.Path : "bellows-" + sb.Variant["material"] + "-";
            System.Func<ItemStack, bool> carried = st => st != null && st.Block != null
                && (isAnvil ? st.Block.Code.Path == prefix : st.Block.Code.Path.StartsWith(prefix));
            int had = CountCarried(carried);
            bool room = false;
            for (int i = 0; i < bag.Count; i++) if (bag[i].Empty) room = true;
            if (!room) throw new TaskFail("free one bag slot before moving the " + kind);
            var lyingBefore = LyingAround(source.ToVec3d(), 5);
            var outcome = new string[3];
            Block was = sb;
            foreach (object s in DigBlock(source, outcome, () =>
            {
                if (ba.GetBlock(source) != was) return kind + " at the source changed; left as it is";
                if (isAnvil && BlockEntityAt<BlockEntityAnvil>(source)?.WorkItemStack != null) return "a piece was laid on the anvil; left as it is";
                return destWhy();
            }, false, BreakWhy.Own)) yield return s;
            if (RelocatableStation(ba.GetBlock(source))) throw new TaskFail(outcome[1] ?? outcome[0] ?? "could not lift the " + kind);
            foreach (object s in SweepUp(lyingBefore, source.ToVec3d(), 5, new string[2])) yield return s;
            if (CountCarried(carried) <= had) throw new TaskFail("the " + kind + " came off but is not in my bag; look on the ground at " + P(source));
            why = destWhy();
            if (why != null) throw new TaskFail(why + "; the " + kind + " is in my bag");
            if (isAnvil)
            {
                var cells = new JArray();
                cells.Add(new JArray(dest.X, dest.Y, dest.Z, prefix));
                foreach (object s in PlaceSkill(new JObject { ["cells"] = cells, ["lay"] = false, ["for"] = o["for"] })) yield return s;
                if (BlockEntityAt<BlockEntityAnvil>(dest) == null) throw new TaskFail("the anvil is not set down at " + P(dest) + "; it stays in my bag");
            }
            else
            {
                Block nb = sapi.World.GetBlock(new AssetLocation("game:" + prefix + side));
                if (nb == null) throw new TaskFail("no block " + prefix + side);
                Vec3d mid = new Vec3d(dest.X + 0.5, dest.Y + 0.5, dest.Z + 0.5);
                foreach (object s in StandBeside(dest)) yield return s;
                why = destWhy();
                if (why != null) throw new TaskFail(why + "; the bellows are in my bag");
                int k = BagFind(carried);
                if (k < 0) throw new TaskFail("lost the bellows from my bag");
                FaceTowards(mid);
                PlayAnim("interactstatic");
                yield return 0.4;
                StopAnim("interactstatic");
                // As placed by a player: the stack goes with the block (crude bellows keep their wear, BEBehaviorDurability).
                ba.SetBlock(nb.Id, dest, bag[k].Itemstack);
                bag[k].TakeOut(1);
                bag[k].MarkDirty();
                SaveBag();
                if (!ba.GetBlock(dest).Code.Path.StartsWith("bellows-")) throw new TaskFail("the bellows did not stand at " + P(dest));
            }
            BlockPos forge = null;
            if (!isAnvil) forge = BlockEntityAt<BlockEntityForge>(dest.AddCopy(BlockFacing.FromCode(side))) != null ? dest.AddCopy(BlockFacing.FromCode(side)) : null;
            job.Status = "moved " + CodeOf(new ItemStack(was)) + " from " + P(source) + " to " + P(dest)
                + (isAnvil ? "" : forge != null ? ", blowing into the forge at " + P(forge) : ", facing " + side + " (no forge there)")
                + "; " + CarriedText();
        }

        /// <summary>
        /// A free cell beside the forge for a moved station: bellows only on its four sides (they blow straight into it), an
        /// anvil also on a corner. On solid ground, empty with headroom, no one in it, not the station's own source cell
        /// unless it already stands there, and the forge keeps another cell to stand at. Nearest to the bot first.
        /// </summary>
        BlockPos BesideForge(BlockPos forge, BlockPos source, bool isAnvil, JObject o)
        {
            var ba = sapi.World.BlockAccessor;
            Vec3d here = bot.ServerPos.XYZ;
            BlockPos best = null; double bestD = 1e9;
            for (int dx = -1; dx <= 1; dx++) for (int dz = -1; dz <= 1; dz++)
            {
                if (dx == 0 && dz == 0) continue;
                if (!isAnvil && dx != 0 && dz != 0) continue;
                var c = forge.AddCopy(dx, 0, dz);
                if (c.Equals(source)) return c;     // it already stands beside the forge
                Block cb = ba.GetBlock(c);
                if ((cb.Id != 0 && cb.Replaceable < 6000) || !FullCube(ba.GetBlock(c.DownCopy(), BlockLayersAccess.Solid)) || OthersIn(c)) continue;
                Block up = ba.GetBlock(c.UpCopy());
                if (up.Id != 0 && up.Replaceable < 6000) continue;
                if (WorkBlocked(c, ForPlayer(o)) != null || Locked(c)) continue;
                int stands = 0;
                for (int ex = -1; ex <= 1; ex++) for (int ez = -1; ez <= 1; ez++)
                {
                    var q = forge.AddCopy(ex, 0, ez);
                    if ((ex != 0 || ez != 0) && !q.Equals(c) && Standable(q)) stands++;
                }
                if (stands == 0) continue;
                double d = here.DistanceTo(new Vec3d(c.X + 0.5, c.Y, c.Z + 0.5)) + (dx != 0 && dz != 0 ? 1 : 0);
                if (d < bestD) { bestD = d; best = c; }
            }
            return best;
        }

        // ---- weldanvil ----

        void LiftAnvilPart(BlockPos at)
        {
            var part = BlockEntityAt<BlockEntityAnvilPart>(at);
            if (part == null) return;
            for (int i = 0; i < part.Inventory.Count; i++)
            {
                ItemSlot sl = part.Inventory[i];
                if (sl.Empty) continue;
                ItemStack rest = PutInBag(sl.TakeOutWhole());
                if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(at.X + 0.5, at.Y + 0.5, at.Z + 0.5));
            }
            sapi.World.BlockAccessor.SetBlock(0, at);
            SaveBag();
        }

        float HeatOf(ItemSlot sl) => sl == null || sl.Empty ? 0 : sl.Itemstack.Collectible.GetTemperature(sapi.World, sl.Itemstack);

        List<BlockPos> ForgesNear(Vec3d around, int r)
        {
            var list = new List<BlockPos>();
            foreach (BlockPos p in FindBlocks(around, r, 6, EntityIs<BlockEntityForge>, 64))
                if (BlockEntityAt<BlockEntityForge>(p) != null) list.Add(p);
            list.Sort((a, b) => a.DistanceTo(around.AsBlockPos).CompareTo(b.DistanceTo(around.AsBlockPos)));
            return list;
        }

        /// <summary>
        /// Where to weld when no place is given: a free cell on solid ground beside the bot as it stands at the forge (the
        /// same room, a step away), not its own cell and not the last cell to stand at the forge from.
        /// </summary>
        BlockPos PickAnvilPlace(BlockPos forge, JObject o)
        {
            var ba = sapi.World.BlockAccessor;
            BlockPos feet = bot.ServerPos.AsBlockPos;
            BlockPos best = null; double bestD = 99;
            for (int dx = -2; dx <= 2; dx++) for (int dz = -2; dz <= 2; dz++) for (int dy = -1; dy <= 1; dy++)
            {
                var c = feet.AddCopy(dx, dy, dz);
                if (BodyIn(bot, c) || c.Equals(forge)) continue;
                Block cb = ba.GetBlock(c);
                if ((cb.Id != 0 && cb.Replaceable < 6000) || !FullCube(ba.GetBlock(c.DownCopy(), BlockLayersAccess.Solid)) || OthersIn(c)) continue;
                if (ba.GetBlock(c.UpCopy()).Id != 0 && ba.GetBlock(c.UpCopy()).Replaceable < 6000) continue;
                if (BlockEntityAt<BlockEntity>(c.DownCopy()) != null) continue;
                if (WorkBlocked(c, ForPlayer(o)) != null) continue;
                int stands = 0;
                for (int ex = -1; ex <= 1; ex++) for (int ez = -1; ez <= 1; ez++)
                {
                    var q = forge.AddCopy(ex, 0, ez);
                    if ((ex != 0 || ez != 0) && !q.Equals(c) && Standable(q)) stands++;
                }
                if (stands == 0) continue;
                double d = Math.Abs(dx) + Math.Abs(dz) + Math.Abs(dy) * 3 + (dx != 0 && dz != 0 ? 0.5 : 0)
                    + 0.3 * Math.Max(Math.Abs(c.X - forge.X), Math.Abs(c.Z - forge.Z));
                if (d < bestD) { bestD = d; best = c; }
            }
            if (best == null) throw new TaskFail("no free cell on solid ground beside me at the forge " + P(forge) + " for the anvil: give at=x,y,z");
            return best;
        }

        IEnumerable<object> WeldAnvilSkill(JObject o)
        {
            var ba = sapi.World.BlockAccessor;
            string metal = (string)o["metal"];
            BlockPos at = o["at"] is JArray aa && aa.Count >= 3 ? new BlockPos((int)aa[0], (int)aa[1], (int)aa[2], 0) : null;
            if (at != null)
            {
                IronAccess(at, o);
                var standing = BlockEntityAt<BlockEntityAnvilPart>(at);
                if (standing != null)
                {
                    // A weld begun and not finished (cooled, or the work stopped): its parts back into the bag, then again.
                    if (metal == null) metal = standing.Block.Variant["metal"];
                    foreach (object s in WalkTo(new Vec3d(at.X + 0.5, at.Y + 0.5, at.Z + 0.5), 2.5)) yield return s;
                    LiftAnvilPart(at);
                    Progress("took the parts of the unfinished weld at " + P(at) + " back into my bag");
                }
            }
            if (metal == null)
            {
                int k = BagFind(st => st.Collectible.Code.Path.StartsWith("anvilpart-base-"));
                if (k >= 0) metal = bag[k].Itemstack.Collectible.Variant["metal"];
                else if (!bot.RightHandItemSlot.Empty && bot.RightHandItemSlot.Itemstack.Collectible.Code.Path.StartsWith("anvilpart-base-"))
                    metal = bot.RightHandItemSlot.Itemstack.Collectible.Variant["metal"];
            }
            if (metal == null) throw new TaskFail("no anvil base (anvilpart-base-<metal>) in my bag: smith both halves first — "
                + "smith what=ingot-iron recipe=anvilpart-base-iron, then recipe=anvilpart-top-iron (5 ingots each)");
            string baseCode = "anvilpart-base-" + metal, topCode = "anvilpart-top-" + metal;
            Block baseBlock = sapi.World.GetBlock(new AssetLocation("game:" + baseCode));
            Block anvilBlock = sapi.World.GetBlock(new AssetLocation("game:anvil-" + metal));
            if (baseBlock == null || anvilBlock == null) throw new TaskFail("the game has no welded anvil of " + metal + " (only iron, meteoriciron, steel)");
            System.Func<ItemStack, bool> isBase = st => st != null && st.Collectible.Code.Path == baseCode;
            System.Func<ItemStack, bool> isTop = st => st != null && st.Collectible.Code.Path == topCode;
            System.Func<ItemStack, bool> isFlux = st => st != null && (st.Collectible.Code.Path == "powder-borax"
                || (st.Collectible.Attributes != null && st.Collectible.Attributes.IsTrue("isFlux")));
            System.Func<ItemStack, bool> isHammer = st => st != null && st.Collectible.Tool == EnumTool.Hammer;

            // Forges: the top waits glowing in the one by the anvil's place, the base comes from the other — one forge heats
            // one piece, and a set-down base cools under 800 °C in about half a minute while a cold top heats for ~50 s.
            Vec3d around = at != null ? new Vec3d(at.X + 0.5, at.Y, at.Z + 0.5) : bot.ServerPos.XYZ;
            BlockPos forgeTop = o["forge2"] is JArray ? StationArg<BlockEntityForge>(o, "forge2", "forge") : null;
            BlockPos forgeBase = o["forge"] is JArray ? StationArg<BlockEntityForge>(o, "forge", "forge") : null;
            var forges = ForgesNear(around, 24);
            if (forgeTop == null) forgeTop = forges.Find(f => !f.Equals(forgeBase));
            if (forgeTop == null) throw new TaskFail("no forge within 24 m");
            if (forgeBase == null) forgeBase = forges.Find(f => !f.Equals(forgeTop));
            bool oneForge = forgeBase == null || forgeBase.Equals(forgeTop);
            if (oneForge) forgeBase = forgeTop;
            // A half left in either forge by a weld that went wrong: into the bag first (both are heated anew).
            foreach (BlockPos f in new[] { forgeTop, forgeBase })
            {
                var fe = BlockEntityAt<BlockEntityForge>(f);
                if (fe == null || fe.WorkItemSlot.Empty || !(isTop(fe.WorkItemSlot.Itemstack) || isBase(fe.WorkItemSlot.Itemstack))) continue;
                foreach (object s in WalkTo(new Vec3d(f.X + 0.5, f.Y + 0.9, f.Z + 0.5), 1.8)) yield return s;
                fe = BlockEntityAt<BlockEntityForge>(f);
                if (fe == null || fe.WorkItemSlot.Empty || !(isTop(fe.WorkItemSlot.Itemstack) || isBase(fe.WorkItemSlot.Itemstack))) continue;
                ItemStack rest = PutInBag(fe.WorkItemSlot.TakeOutWhole());
                if (rest != null) { fe.WorkItemSlot.Itemstack = rest; throw new TaskFail("my bag is full: no room for the anvil half in the forge"); }
                fe.WorkItemSlot.MarkDirty(); fe.MarkDirty(true); SaveBag();
            }
            // What it takes: both halves, a pinch of borax, a hammer, tongs for the hot metal.
            foreach (object s in IronStock(isBase, 1, "anvil base halves")) yield return s;
            foreach (object s in IronStock(isTop, 1, "anvil top halves")) yield return s;
            if (CountCarried(isFlux) < 1)
                foreach (object s in GatherSome(isFlux, 1, new int[1])) yield return s;
            if (CountCarried(isFlux) < 1) throw new TaskFail("need powdered borax (powder-borax) as flux: none in my bag or the chests nearby");
            if (CountCarried(isHammer) < 1) { foreach (object s in Fetch("hammer")) yield return s; Unequip(); }
            if (CountCarried(isHammer) < 1) throw new TaskFail("need a hammer for the weld");
            foreach (object s in FetchTo("tongs", true, 16)) yield return s;

            if (at != null)
            {
                Block cb = ba.GetBlock(at);
                if ((cb.Id != 0 && cb.Replaceable < 6000) || !FullCube(ba.GetBlock(at.DownCopy(), BlockLayersAccess.Solid)))
                    throw new TaskFail("the anvil's place " + P(at) + " is not free on solid ground");
            }
            Vec3d spot = at == null ? null : new Vec3d(at.X + 0.5, at.Y + 0.6, at.Z + 0.5);
            string last = null;
            for (int attempt = 1; attempt <= 3; attempt++)
            {
                if (!oneForge)
                {
                    // The top first, into the forge by the anvil's place: it heats there while the base heats in the other.
                    var ft = BlockEntityAt<BlockEntityForge>(forgeTop);
                    if (ft == null) throw new TaskFail("the forge at " + P(forgeTop) + " is gone");
                    if (ft.WorkItemSlot.Empty || !isTop(ft.WorkItemSlot.Itemstack))
                        foreach (object s in HeatAtForge(forgeTop, isTop, 0, true)) yield return s;
                    if (at == null)
                    {
                        foreach (object s in WalkTo(new Vec3d(forgeTop.X + 0.5, forgeTop.Y + 0.9, forgeTop.Z + 0.5), 1.8)) yield return s;
                        at = PickAnvilPlace(forgeTop, o);
                        spot = new Vec3d(at.X + 0.5, at.Y + 0.6, at.Z + 0.5);
                        Progress("the anvil will stand at " + P(at) + ", beside the forge at " + P(forgeTop));
                    }
                }
                foreach (object s in HeatAtForge(forgeBase, isBase, 1150)) yield return s;
                float hot = HeatOf(bot.RightHandItemSlot);
                if (at == null)
                {
                    at = PickAnvilPlace(forgeBase, o);
                    spot = new Vec3d(at.X + 0.5, at.Y + 0.6, at.Z + 0.5);
                    Progress("the anvil will stand at " + P(at) + ", beside the forge at " + P(forgeBase));
                }
                if (oneForge && hot < 940)
                {
                    // One forge that does not get the base hot enough to wait out the top's heating (SB11: a set-down base
                    // cooled 985 → 930 °C in 23 s, a cold top took ~50 s to 860 °C): no weld can hold.
                    Unequip();
                    throw new TaskFail("one forge here gets the base only to " + (int)hot + " °C: it would cool under 800 °C before the top is hot "
                        + "(~50 s in the forge). Welding needs two forges a few steps apart (the top glowing in one while the base "
                        + "heats in the other) or bellows that get this one hotter; the halves are in my bag");
                }
                foreach (object s in StandBeside(at)) yield return s;
                {
                    Block cb = ba.GetBlock(at);
                    if ((cb.Id != 0 && cb.Replaceable < 6000) || OthersIn(at)) { Unequip(); throw new TaskFail("the anvil's place " + P(at) + " got taken"); }
                }
                ItemSlot hand = bot.RightHandItemSlot;
                if (!isBase(hand.Itemstack)) throw new TaskFail("lost the hot base on the way");
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                ba.SetBlock(baseBlock.Id, at, hand.Itemstack);           // as a player sets it down: its heat goes with it
                hand.TakeOut(1); hand.MarkDirty(); SyncGear();
                var part = BlockEntityAt<BlockEntityAnvilPart>(at);
                if (part == null || part.Inventory[0].Empty) throw new TaskFail("the base did not stand at " + P(at));
                // Borax on the base.
                if (!Equip(isFlux)) { LiftAnvilPart(at); throw new TaskFail("lost the borax"); }
                PlayAnim("interactstatic");
                yield return 0.4;
                StopAnim("interactstatic");
                part = BlockEntityAt<BlockEntityAnvilPart>(at);
                if (part == null) throw new TaskFail("the base at " + P(at) + " is gone");
                part.Inventory[1].Itemstack = bot.RightHandItemSlot.TakeOut(1);
                part.Inventory[1].MarkDirty();
                bot.RightHandItemSlot.MarkDirty(); SyncGear();
                part.MarkDirty(true);
                Unequip();
                Progress("set the base down at " + P(at) + " at " + (int)HeatOf(part.Inventory[0]) + " °C and put borax on it");
                // The top, glowing, out of its forge (from cold if there is only one forge).
                foreach (object s in HeatAtForge(forgeTop, isTop, 860)) yield return s;
                foreach (object s in StandBeside(at)) yield return s;
                part = BlockEntityAt<BlockEntityAnvilPart>(at);
                if (part == null) throw new TaskFail("the base at " + P(at) + " is gone");
                float tb = HeatOf(part.Inventory[0]), tt = HeatOf(bot.RightHandItemSlot);
                if (tb < 805 || tt < 805)
                {
                    last = "the " + (tb < 805 ? "base cooled to " + (int)tb : "top cooled to " + (int)tt) + " °C before the blows";
                    Unequip();
                    LiftAnvilPart(at);
                    if (oneForge) break;
                    Progress(last + "; parts back into my bag, again (" + attempt + "/3)");
                    continue;
                }
                if (!isTop(bot.RightHandItemSlot.Itemstack)) throw new TaskFail("lost the hot top on the way");
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                part.Inventory[2].Itemstack = bot.RightHandItemSlot.TakeOut(1);
                part.Inventory[2].MarkDirty();
                bot.RightHandItemSlot.MarkDirty(); SyncGear();
                part.MarkDirty(true);
                // The blows, quick, while both glow: twelve that land weld it (OnHammerHitOver wants a player — done here).
                if (!Equip(isHammer)) { LiftAnvilPart(at); throw new TaskFail("lost my hammer"); }
                int blows = 0;
                bool cooled = false;
                while (part.hammerHits <= 11)
                {
                    part = BlockEntityAt<BlockEntityAnvilPart>(at);
                    if (part == null) throw new TaskFail("the anvil parts at " + P(at) + " are gone");
                    if (!part.TestReadyToMerge(false)) { cooled = true; break; }
                    ItemSlot hammer = bot.RightHandItemSlot;
                    if (!isHammer(hammer.Itemstack)) throw new TaskFail("my hammer broke");
                    FaceTowards(spot);
                    PlayAnim("smithingwide", 1.6f);
                    yield return 0.3;
                    part = BlockEntityAt<BlockEntityAnvilPart>(at);
                    if (part == null) throw new TaskFail("the anvil parts at " + P(at) + " are gone");
                    if (!part.TestReadyToMerge(false)) { StopAnim("smithingwide"); cooled = true; break; }
                    part.hammerHits++;
                    blows++;
                    sapi.World.PlaySoundAt(AnvilHitSound, spot.X, spot.Y, spot.Z, null, 0.9f + (float)sapi.World.Rand.NextDouble() * 0.2f, 16f, 0.8f);
                    hammer.Itemstack.Collectible.DamageItem(sapi.World, bot, hammer);
                    hammer.MarkDirty();
                    yield return 0.15;
                    StopAnim("smithingwide");
                }
                if (cooled)
                {
                    last = "the parts cooled under 800 °C after " + blows + " blows (base " + (int)HeatOf(part.Inventory[0]) + " °C, top " + (int)HeatOf(part.Inventory[2]) + " °C)";
                    Unequip();
                    LiftAnvilPart(at);
                    if (oneForge) break;
                    Progress(last + "; parts back into my bag, again (" + attempt + "/3)");
                    continue;
                }
                float fb = HeatOf(part.Inventory[0]), ftop = HeatOf(part.Inventory[2]);
                ba.SetBlock(anvilBlock.Id, at);
                SyncGear();
                if (BlockEntityAt<BlockEntityAnvil>(at) == null) throw new TaskFail("the weld did not turn into an anvil at " + P(at));
                Unequip();
                job.Status = "welded anvil-" + metal + " at " + P(at) + " from " + baseCode + " + borax + " + topCode + " in " + blows
                    + " blows (base " + (int)fb + " °C, top " + (int)ftop + " °C at the last)"
                    + (oneForge ? "" : "; forges " + P(forgeBase) + " (base) and " + P(forgeTop) + " (top)") + "; " + CarriedText();
                yield break;
            }
            throw new TaskFail(oneForge
                ? "the weld did not hold: " + last + " — one forge is not enough here (the top heats ~50 s while the set-down base "
                  + "cools); welding needs a second forge a few steps away; the halves and borax are in my bag"
                : "the weld did not hold in 3 tries: " + last + "; the halves and borax are in my bag (the anvil's place should be "
                  + "right next to the forge at " + P(forgeTop) + ", the other forge near)");
        }
    }
}
