using System;
using System.Collections.Generic;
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
        // 1.22.7 exposes CanAdd/TryIgnite but TryAdd requires a player. Move real stacks
        // only after CanAdd, into the same slots and with the same fuel ratio as TryAdd.
        static readonly FieldInfo BloomInventory = typeof(BlockEntityBloomery).GetField("bloomeryInv", BindingFlags.Instance | BindingFlags.NonPublic);
        static readonly MethodInfo HelveCheck = typeof(BEHelveHammer).GetMethod("CheckValidToggleAndNotObstructed", BindingFlags.Instance | BindingFlags.NonPublic);
        static readonly FieldInfo HelveObstructed = typeof(BEHelveHammer).GetField("obstructed", BindingFlags.Instance | BindingFlags.NonPublic);

        void IronAccess(BlockPos p, JObject o)
        {
            string blocked = WorkBlocked(p, ForPlayer(o));
            if (blocked != null) throw new TaskFail(blocked);
            if (Locked(p)) throw new TaskFail("station is locked: " + P(p));
        }

        BlockPos IronPos(JObject o, string key = "pos")
        {
            var a = o[key] as JArray;
            if (a == null || a.Count != 3) throw new TaskFail(key + "=[x,y,z] is required");
            return new BlockPos((int)a[0], (int)a[1], (int)a[2], 0);
        }

        /// <summary>n of it in the bag, the rest from the stores near; what: its name for the answer (18.10 13:27, e233:
        /// «not enough materials: need 8» — Михаил guessed hematite, then charcoal; it was 8 fire bricks, burnedbrick-fire,
        /// and his 48 claybricks-good-fire are brick blocks).</summary>
        IEnumerable<object> IronStock(System.Func<ItemStack, bool> match, int n, string what = "materials")
        {
            Unequip();
            int need = n - CountCarried(match);
            if (need > 0) foreach (object s in GatherSome(match, need, new int[1])) yield return s;
            int have = CountCarried(match);
            if (have < n) throw new TaskFail("not enough " + what + ": need " + n + ", have " + have
                + " (none more in the stores near me); " + CarriedText(), "no_item");
        }

        InventoryBase BloomInv(BlockEntityBloomery be)
        {
            if (be == null || BloomInventory == null) throw new TaskFail("no supported bloomery at this position");
            return (InventoryBase)BloomInventory.GetValue(be);
        }

        string BloomState(BlockEntityBloomery be)
        {
            var inv = BloomInv(be);
            return "bloomery " + P(be.Pos) + ": burning=" + be.IsBurning + ", ore=" + CodeOf(inv[1]) + " x" + inv[1].StackSize
                + ", fuel=" + CodeOf(inv[0]) + " x" + inv[0].StackSize + ", output=" + CodeOf(inv[2]) + " x" + inv[2].StackSize;
        }

        IEnumerable<object> BloomerySkill(JObject o)
        {
            string action = (string)o["action"] ?? "start";
            if (((bool?)o["all"] ?? false) || (action == "build" && o["pos"] == null))
            {
                foreach (object s in BloomeryMany(o, action)) yield return s;
                yield break;
            }
            BlockPos p = IronPos(o);
            for (int i = 0; i < 40 && LoadArea(p.X, p.Z, p.X, p.Z) > 0; i++) yield return .25;
            IronAccess(p, o);
            if (action == "build")
            {
                string facing = (string)o["side"] ?? "north";
                if (facing != "north" && facing != "south" && facing != "east" && facing != "west") throw new TaskFail("side=north|south|east|west");
                var ba = sapi.World.BlockAccessor;
                // pos over grass or snow, a cell up in the air: down to the cell on the ground, as a player sets it there
                // (22.10 e464: Михаил's pos=…,116,… over the tall grass — «nothing to set against yet»).
                for (int d = 0; d < 3 && !(ba.GetBlock(p) is BlockBloomery) && BloomGap(p) && BloomGap(p.DownCopy()); d++) p = p.DownCopy();
                IronAccess(p, o);
                IronAccess(p.UpCopy(), o);
                // Preflight both cells before spending bricks or placing either component.
                Block bottom = ba.GetBlock(p), top = ba.GetBlock(p.UpCopy());
                if (!BloomGap(p) && !(bottom is BlockBloomery))
                    throw new TaskFail("bloomery base site is occupied by " + bottom.Code.ToShortString() + " at " + P(p)
                        + (bottom.SideSolid[BlockFacing.UP.Index] && BloomGap(p.UpCopy()) ? " (the ground: pos is the cell above it, " + P(p.UpCopy()) + ")" : ""));
                if (!BloomGap(p.UpCopy()) && top.Code.Path != "bloomerychimney")
                    throw new TaskFail("bloomery chimney site is occupied by " + top.Code.ToShortString() + " at " + P(p.UpCopy()));
                string[] codes = { "bloomerybase-north", "bloomerychimney" };
                bool[] missing = { !(bottom is BlockBloomery), top.Code.Path != "bloomerychimney" };
                for (int k = 0; k < 2; k++)
                {
                    if (!missing[k]) continue;
                    var match = KindOf(codes[k]).Match;
                    if (CountCarried(match) == 0)
                        foreach (object s in GatherSome(match, 1, new int[1])) yield return s;
                    if (CountCarried(match) == 0)
                    {
                        foreach (object s in IronStock(Matcher("=burnedbrick-fire"), k == 0 ? 8 : 4,
                            "fire bricks (burnedbrick-fire, the loose fired bricks; claybricks-* are brick blocks) for the "
                            + (k == 0 ? "bloomery base" : "chimney"))) yield return s;
                        foreach (object s in CraftSkill(new JObject { ["what"] = codes[k], ["n"] = 1 })) yield return s;
                    }
                }
                var cells = new JArray();
                if (missing[0]) cells.Add(new JArray(p.X,p.Y,p.Z,"bloomerybase-"+facing));
                if (cells.Count > 0) foreach (object s in PlaceSkill(new JObject { ["cells"] = cells, ["lay"] = false, ["for"] = o["for"] })) yield return s;
                // The chimney is Unplaceable on its own. A player's click on the base
                // calls DoPlaceBlock at base.Up(), bypassing ordinary free placement.
                if (missing[1] && BlockEntityAt<BlockEntityBloomery>(p)!=null)
                {
                    foreach (object s in Fetch("=bloomerychimney")) yield return s;
                    foreach (object s in WalkTo(p.ToVec3d().Add(.5,.5,.5),1.8)) yield return s;
                    IronAccess(p,o); IronAccess(p.UpCopy(),o);
                    var hand=bot.RightHandItemSlot;
                    var stack=hand.Itemstack;
                    if (stack==null || stack.Collectible.Code.Path!="bloomerychimney" || !ba.GetBlock(p.UpCopy()).IsReplacableBy(stack.Block) || AnyoneIn(p.UpCopy()))
                        throw new TaskFail("chimney cannot be fitted; base and materials preserved");
                    var sel=new BlockSelection { Position=p.UpCopy(), Face=BlockFacing.UP };
                    if (!stack.Block.DoPlaceBlock(sapi.World,null,sel,stack)) throw new TaskFail("chimney placement refused");
                    hand.TakeOut(1); hand.MarkDirty(); SyncGear(); SaveBag();
                }
                if (BlockEntityAt<BlockEntityBloomery>(p) == null || ba.GetBlock(p.UpCopy()).Code.Path != "bloomerychimney")
                    throw new TaskFail("bloomery construction incomplete; " + job.Status);
                job.Status = "built bloomery base and chimney at " + P(p);
                yield break;
            }
            var be = BlockEntityAt<BlockEntityBloomery>(p);
            var inv = BloomInv(be);
            if (action == "status") { job.Status = BloomState(be); yield break; }
            if (action == "take")
            {
                if (be.IsBurning) throw new TaskFail("bloomery is still burning; do not break it (ore would be lost)");
                if (inv[2].Empty) throw new TaskFail("bloomery has no finished output; left intact");
                string outputCode=inv[2].Itemstack.Collectible.Code.ToShortString();
                int outputQuantity=inv[2].StackSize, carriedOutput=CountCarried(Matcher("="+outputCode));
                foreach (object s in FetchTo("tongs", true, 16)) yield return s;
                IronAccess(p.UpCopy(), o);
                var before = LyingAround(p.ToVec3d(), 5);
                var had = Carried();
                foreach (BlockPos q in new BlockPos[] { p.UpCopy(), p })
                {
                    Block expected = sapi.World.BlockAccessor.GetBlock(q);
                    if (q.Y != p.Y && expected.Code.Path != "bloomerychimney") continue;
                    var outcome = new string[3];
                    foreach (object s in DigBlock(q, outcome, () =>
                    {
                        IronAccess(q, o);
                        if (BlockEntityAt<BlockEntityBloomery>(p)!=be) return "bloomery base changed while dismantling";
                        if (sapi.World.BlockAccessor.GetBlock(q).Id != expected.Id) return "bloomery changed while dismantling";
                        return be.IsBurning ? "bloomery started burning" : null;
                    }, false, BreakWhy.Own)) yield return s;
                    if (sapi.World.BlockAccessor.GetBlock(q).Id == expected.Id) throw new TaskFail(outcome[1] ?? outcome[0] ?? "could not dismantle bloomery");
                }
                foreach (object s in SweepUp(before, p.ToVec3d(), 5, new string[2])) yield return s;
                if (CountCarried(Matcher("="+outputCode))-carriedOutput<outputQuantity)
                    throw new TaskFail("bloomery dismantled but not all output collected; free bag space and pick up "+outputCode+" near "+P(p));
                job.Status = "dismantled finished bloomery; got " + Gained(had) + "; " + CarriedText();
                yield break;
            }
            if (action != "start") throw new TaskFail("bloomery action=build|start|status|take");
            if (be.IsBurning) { job.Status = "already burning; " + BloomState(be); yield break; }
            if (!inv[2].Empty) throw new TaskFail("finished output remains: bloomery action=take first");
            if (sapi.World.BlockAccessor.GetBlock(p.UpCopy()).Code.Path != "bloomerychimney") throw new TaskFail("bloomery needs its chimney");
            string what = (string)o["what"] ?? "nugget-hematite";
            var ore = Matcher("=" + what.TrimStart('='));
            var item = sapi.World.GetItem(new AssetLocation(what.TrimStart('=')));
            if (item == null) throw new TaskFail("unknown ore: " + what);
            var sample = new ItemStack(item);
            var cp = sample.Collectible.GetCombustibleProperties(sapi.World, sample, null);
            if (cp == null || cp.SmeltedStack == null || cp.MeltingPoint < 1000 || cp.MeltingPoint >= 1500) throw new TaskFail("this material cannot be smelted in a bloomery");
            int ratio = sample.ItemAttributes?["bloomeryFuelRatio"].AsInt(cp.SmeltedRatio) ?? cp.SmeltedRatio;
            int n = (int?)o["n"] ?? cp.SmeltedRatio;
            if (ratio <= 0 || cp.SmeltedRatio <= 0 || n <= 0 || n > ratio * 6 || n % cp.SmeltedRatio != 0)
                throw new TaskFail("ore quantity must be a whole output batch, up to " + (ratio*6));
            if (!inv[1].Empty && (!ore(inv[1].Itemstack) || inv[1].StackSize > n)) throw new TaskFail("bloomery holds a different or larger batch; left intact");
            int fuels = (int)Math.Ceiling((double)n / ratio);
            string fuelCode = (string)o["fuel"] ?? (inv[0].Empty ? "charcoal" : inv[0].Itemstack.Collectible.Code.ToShortString());
            var fuelItem = sapi.World.GetItem(new AssetLocation(fuelCode));
            var fs = fuelItem == null ? null : new ItemStack(fuelItem);
            var fp = fs?.Collectible.GetCombustibleProperties(sapi.World, fs, null);
            if (fp == null || fp.BurnTemperature < 1200 || fp.BurnDuration <= 30) throw new TaskFail("fuel must burn at least 1200 C and longer than 30 seconds");
            var fuel = Matcher("="+fuelCode);
            if (!inv[0].Empty && !fuel(inv[0].Itemstack)) throw new TaskFail("bloomery already holds different fuel");
            // Complete all supply checks before loading; failures leave a resumable physical batch.
            foreach (object s in IronStock(ore, n-inv[1].StackSize, "ore (" + what.TrimStart('=') + ")")) yield return s;
            foreach (object s in IronStock(fuel, Math.Max(0,fuels-inv[0].StackSize), "fuel (" + fuelCode + ")")) yield return s;
            if (!Equip(IsIgniter)) foreach (object s in Fetch("firestarter|torch-basic-lit")) yield return s;
            if (!IsIgniter(bot.RightHandItemSlot.Itemstack)) throw new TaskFail("need a firestarter or lit torch");
            foreach (object s in WalkTo(p.ToVec3d().Add(.5,.5,.5), 1.8)) yield return s;
            for (int slot = 1; slot >= 0; slot--)
            {
                int target = slot == 1 ? n : fuels;
                var match = slot == 1 ? ore : fuel;
                while (inv[slot].StackSize < target)
                {
                    IronAccess(p,o);
                    if (BlockEntityAt<BlockEntityBloomery>(p) != be) throw new TaskFail("bloomery changed while loading");
                    int k = BagFind(match);
                    if (k < 0 || !be.CanAdd(bag[k].Itemstack,1) || bag[k].TryPutInto(sapi.World,inv[slot],1) != 1)
                        throw new TaskFail("bloomery refused material; partial load preserved");
                    SaveBag(); be.MarkDirty(true);
                    yield return .08;
                }
            }
            PlayAnim("interactstatic");
            yield return 3;
            StopAnim("interactstatic");
            IronAccess(p,o);
            if (BlockEntityAt<BlockEntityBloomery>(p) != be || !IsIgniter(bot.RightHandItemSlot.Itemstack) || !be.TryIgnite())
                throw new TaskFail("could not ignite; loaded materials preserved");
            var igniter=bot.RightHandItemSlot;
            if (igniter.Itemstack.Collectible.Code.Path.StartsWith("firestarter"))
            {
                igniter.Itemstack.Collectible.DamageItem(sapi.World,bot,igniter);
                igniter.MarkDirty(); SyncGear();
            }
            // told when the bloom is done (Ready.cs) — the body does not stand by it meanwhile (15.11 parked.py)
            RecordWork("bloomery", p, n + " " + what.TrimStart('=') + " smelting", 10.0);
            job.Status = "lit: " + n + " " + what + " + " + fuels + " " + fuelCode + "; 10 game hours (about " + N(RealMinutes(10.0))
                + " min), then action=take; " + BloomState(be);
        }

        /// <summary>A cell a bloomery's base or chimney may go in: air, or what a player's placing replaces — tall grass, snow,
        /// flowers (Replaceable 6000+, as Placing.cs counts it). 22.10 e464: with 109 columns of tall grass about the standing
        /// bloomery every cell beside it was «occupied», bloom build found none.</summary>
        bool BloomGap(BlockPos q)
        {
            Block b = sapi.World.BlockAccessor.GetBlock(q, BlockLayersAccess.Solid);
            return b.Id == 0 || b.Replaceable >= 6000;
        }

        /// <summary>The bloomeries within r of c, nearest to the bot first.</summary>
        List<BlockPos> BloomeriesNear(BlockPos c, int r)
        {
            var list = new List<BlockPos>();
            var ba = sapi.World.BlockAccessor;
            for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                    for (int dy = -3; dy <= 3; dy++)
                    {
                        var q = new BlockPos(c.X + dx, c.Y + dy, c.Z + dz, 0);
                        if (ba.GetBlockEntity(q) is BlockEntityBloomery) list.Add(q);
                    }
            Vec3d me = bot.ServerPos.XYZ;
            list.Sort((a, b) => a.DistanceSqTo(me.X, me.Y, me.Z).CompareTo(b.DistanceSqTo(me.X, me.Y, me.Z)));
            return list;
        }

        /// <summary>
        /// Where a new bloomery goes: beside those standing, in their row (a cell free for the base and the chimney, on firm
        /// ground, not in a gate's or a door's way), facing as they face; with none standing — at c or next to it.
        /// </summary>
        BlockPos BloomerySite(BlockPos c, int r, out string side)
        {
            var ba = sapi.World.BlockAccessor;
            string facing = "north";
            System.Func<BlockPos, bool> passage = q =>
            {
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    string code = ba.GetBlock(q.AddCopy(f)).Code?.Path ?? "";
                    if (code.Contains("gate") || code.Contains("door")) return true;
                }
                return false;
            };
            System.Func<BlockPos, bool> free = q => BloomGap(q) && BloomGap(q.UpCopy())
                && ba.GetBlock(q.DownCopy()).SideSolid[BlockFacing.UP.Index] && !AnyoneIn(q) && !AnyoneIn(q.UpCopy())
                && !passage(q) && !Locked(q);
            List<BlockPos> have = BloomeriesNear(c, r);
            BlockPos best = null;
            double bestScore = double.MaxValue;
            foreach (BlockPos b in have)
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos q = b.AddCopy(f);
                    if (!free(q)) continue;
                    // In the row (one beside it on the other side too) before a new row; nearest to the centre after.
                    double score = q.DistanceSqTo(c.X + .5, c.Y + .5, c.Z + .5)
                        - (ba.GetBlockEntity(b.AddCopy(f.Opposite)) is BlockEntityBloomery ? 400 : 0);
                    if (score < bestScore)
                    {
                        bestScore = score;
                        best = q;
                        facing = ba.GetBlock(b).Variant["side"] ?? "north";
                    }
                }
            side = facing;
            if (best != null || have.Count > 0) return best;
            for (int d = 0; d <= 3 && best == null; d++)
                for (int dx = -d; dx <= d && best == null; dx++)
                    for (int dz = -d; dz <= d && best == null; dz++)
                        for (int dy = -1; dy <= 1 && best == null; dy++)
                        {
                            var q = new BlockPos(c.X + dx, c.Y + dy, c.Z + dz, 0);
                            if (free(q)) best = q;
                        }
            return best;
        }

        /// <summary>
        /// Several bloomeries at once (18.10 e239: «паком поставить кучу печек и заложить их сразу все, по одной
        /// очень долго» — Михаил lit four with an order each and told him from memory which still burned). all=true: every
        /// bloomery within r (12) of near= / pos= / the bot — status lists them; start loads and lights each one free, full
        /// batches (or n= each) while the ore lasts; take empties each finished one. build without pos= (count=N): new ones
        /// in a row beside those standing (e234: Михаил set one outside past the yard's gate: «поставил бы рядом
        /// с первой печкой»).
        /// </summary>
        IEnumerable<object> BloomeryMany(JObject o, string action)
        {
            BlockPos c = o["near"] is JArray ? IronPos(o, "near") : o["pos"] is JArray ? IronPos(o) : bot.ServerPos.AsBlockPos;
            int r = Math.Max(2, Math.Min(24, (int?)o["r"] ?? 12));
            for (int i = 0; i < 40 && LoadArea(c.X - r, c.Z - r, c.X + r, c.Z + r) > 0; i++) yield return .25;
            var lines = new List<string>();
            int done = 0;
            if (action == "build")
            {
                int count = Math.Max(1, Math.Min(8, (int?)o["count"] ?? 1));
                for (int k = 0; k < count; k++)
                {
                    string side = null;
                    // One left without its chimney is finished first (e234: «бросает сборку недостроенной»).
                    BlockPos site = BloomeriesNear(c, r).Find(q => sapi.World.BlockAccessor.GetBlock(q.UpCopy()).Code?.Path != "bloomerychimney");
                    if (site != null) side = sapi.World.BlockAccessor.GetBlock(site).Variant["side"];
                    else site = BloomerySite(c, r, out side);
                    if (site == null)
                    {
                        lines.Add("no free cell beside the bloomeries " + (k == 0 ? "near " + P(c) : "built")
                            + " (firm ground, room for the chimney, not in a gate's way): give pos=x,y,z");
                        break;
                    }
                    var sub = new JObject { ["pos"] = new JArray(site.X, site.Y, site.Z), ["action"] = "build", ["side"] = (string)o["side"] ?? side, ["for"] = o["for"] };
                    string fail = null;
                    IEnumerator<object> it = BloomerySkill(sub).GetEnumerator();
                    while (true)
                    {
                        try { if (!it.MoveNext()) break; }
                        catch (TaskFail f) { fail = f.Message; break; }
                        yield return it.Current;
                    }
                    if (fail != null) { lines.Add(P(site) + ": " + fail); break; }
                    lines.Add("built at " + P(site));
                    done++;
                }
                job.Status = "bloomeries built " + done + ": " + string.Join("; ", lines) + "; " + CarriedText();
                if (done == 0) throw new TaskFail(job.Status);
                yield break;
            }
            List<BlockPos> sites = BloomeriesNear(c, r);
            if (sites.Count == 0)
                throw new TaskFail("no bloomery within " + r + " m of " + P(c) + ": bloom build [N] puts new ones beside the standing, or bloom pos=x,y,z");
            if (action == "status")
            {
                foreach (BlockPos q in sites)
                {
                    var b = BlockEntityAt<BlockEntityBloomery>(q);
                    var bi = BloomInv(b);
                    lines.Add(BloomState(b) + (b.IsBurning ? "" : !bi[2].Empty ? " — finished: take" : bi[1].Empty ? " — empty: start" : " — loaded, not lit: start"));
                }
                job.Status = sites.Count + " bloomeries: " + string.Join("; ", lines);
                yield break;
            }
            if (action != "start" && action != "take") throw new TaskFail("bloomery all=true action=status|start|take, or action=build [count=N]");
            string what = ((string)o["what"] ?? "nugget-hematite").TrimStart('=');
            var oreItem = sapi.World.GetItem(new AssetLocation(what));
            if (action == "start" && oreItem == null) throw new TaskFail("unknown ore: " + what);
            var ore = Matcher("=" + what);
            foreach (BlockPos q in sites)
            {
                var b = BlockEntityAt<BlockEntityBloomery>(q);
                if (b == null) continue;
                var bi = BloomInv(b);
                var sub = new JObject { ["pos"] = new JArray(q.X, q.Y, q.Z), ["action"] = action, ["for"] = o["for"] };
                if (action == "take")
                {
                    if (b.IsBurning) { lines.Add(P(q) + ": still burning"); continue; }
                    if (bi[2].Empty) { lines.Add(P(q) + ": nothing finished"); continue; }
                }
                else
                {
                    if (b.IsBurning) { lines.Add(P(q) + ": already burning"); continue; }
                    if (!bi[2].Empty) { lines.Add(P(q) + ": finished output waits (take first)"); continue; }
                    if (sapi.World.BlockAccessor.GetBlock(q.UpCopy()).Code.Path != "bloomerychimney") { lines.Add(P(q) + ": no chimney"); continue; }
                    if (!bi[1].Empty && !ore(bi[1].Itemstack)) { lines.Add(P(q) + ": holds other ore " + CodeOf(bi[1])); continue; }
                    // A full batch each, or n=; what the bag and the stores near hold, in whole batches.
                    var sample = new ItemStack(oreItem);
                    var cp = sample.Collectible.GetCombustibleProperties(sapi.World, sample, null);
                    int per = cp == null ? 0 : cp.SmeltedRatio;
                    int ratio = sample.ItemAttributes?["bloomeryFuelRatio"].AsInt(per) ?? per;
                    if (per <= 0) throw new TaskFail("this material cannot be smelted in a bloomery");
                    int full = Math.Min(ratio * 6, Math.Max(per, (int?)o["n"] ?? ratio * 6));
                    int more = full - bi[1].StackSize;
                    if (more > CountCarried(ore)) foreach (object s in GatherSome(ore, more - CountCarried(ore), new int[1])) yield return s;
                    int n = (bi[1].StackSize + Math.Min(more, CountCarried(ore))) / per * per;
                    if (n <= 0 || n < bi[1].StackSize) { lines.Add("the ore ran out (" + what + ")"); break; }
                    sub["n"] = n;
                    sub["what"] = what;
                    if (o["fuel"] != null) sub["fuel"] = o["fuel"];
                }
                string fail = null;
                IEnumerator<object> it = BloomerySkill(sub).GetEnumerator();
                while (true)
                {
                    try { if (!it.MoveNext()) break; }
                    catch (TaskFail f) { fail = f.Message; break; }
                    yield return it.Current;
                }
                if (fail != null) { lines.Add(P(q) + ": " + fail); if (fail.StartsWith("not enough")) break; continue; }
                lines.Add(P(q) + ": " + (action == "start" ? "lit, " + (int)sub["n"] + " " + what : "taken"));
                done++;
            }
            job.Status = (action == "start" ? "bloomeries lit " : "bloomeries emptied ") + done + " of " + sites.Count + ": " + string.Join("; ", lines)
                + (action == "start" && done > 0 ? "; 10 game hours, then bloom take (all of them)" : "") + "; " + CarriedText();
            if (done == 0) throw new TaskFail(job.Status);
        }

        string HelveReady(BEHelveHammer h, bool power)
        {
            if (h == null) return "helve hammer base is missing";
            if (h.HammerStack == null) return "helve hammer needs an installed hammer";
            if (HelveCheck == null || HelveObstructed == null) return "unsupported helve hammer API";
            HelveCheck.Invoke(h,null);
            if ((bool)HelveObstructed.GetValue(h)) return "helve hammer swing is obstructed or toggle is wrongly oriented";
            var toggle = sapi.World.BlockAccessor.GetBlockEntity(h.Pos.AddCopy(h.facing.Normali))?.GetBehavior<BEBehaviorMPToggle>();
            if (toggle == null || !toggle.ValidHammerBase(h.Pos)) return "helve hammer needs a perpendicular toggle one block ahead";
            if (power && (toggle.Network == null || Math.Abs(toggle.Network.Speed * toggle.GearedRatio) < .001f))
                return "helve hammer has no rotating mechanical power; check wind, axle and clutch";
            return null;
        }

        /// <summary>hand=false|no|нет|0|off: the helve alone, no hammer by hand beside it nor on another anvil.</summary>
        static bool HandOff(JObject o) => o["hand"]!=null && !(o["hand"] is JArray)
            && Array.IndexOf(new[]{"false","no","нет","0","off"},o["hand"].ToString().ToLowerInvariant())>=0;

        bool HammerCarried() => BagFind(st=>st.Collectible.Tool==EnumTool.Hammer)>=0 || bot.RightHandItemSlot.Itemstack?.Collectible.Tool==EnumTool.Hammer;

        /// <summary>
        /// Blows by hand on the bloom under the helve while the helve strikes it too, as a smith helps a slow helve (the player
        /// 23.10 e469, the wind weak: «взять обычный молоток в свои руки, и откалывать мусор от крицы параллельно с
        /// автомолотом»; the game's anvil takes a player's blows whatever the helve does). Until `leave` says so, the bloom
        /// cools, or the two of us finish it. stat[0]: the voxels my own blows did (each blow counted in the same tick it
        /// lands, so the helve's strikes between are not mine); why[0]: what stopped the hand otherwise (the hammer broke).
        /// </summary>
        IEnumerable<object> HelpHelve(BlockPos anvilPos, Action<BlockEntityAnvil> check, System.Func<bool> leave, System.Action onHit, int[] stat, string[] why)
        {
            if (!Equip(st=>st.Collectible.Tool==EnumTool.Hammer)) { why[0]="no hammer at hand"; yield break; }
            var anvil=BlockEntityAt<BlockEntityAnvil>(anvilPos);
            if (anvil==null) yield break;
            System.Func<int> left=()=>anvil.WorkItemStack==null ? 0 : Math.Max(0,VoxelsLeft(anvil));
            IEnumerator<object> it=Hammer(anvilPos,onHit,check,()=>why[0]="the piece is short of metal for my blows",true).GetEnumerator();
            try
            {
                while (true)
                {
                    int before=left();
                    try { if (!it.MoveNext()) break; }
                    catch (TaskFail f)
                    {
                        // The helve struck the last voxel during my swing: done, no fault of the hand.
                        if (anvil.WorkItemStack!=null || f.Message.Contains("hammer")) why[0]=f.Message;
                        break;
                    }
                    stat[0]+=Math.Max(0,before-left());
                    if (leave()) break;
                    yield return it.Current;
                }
            }
            finally { it.Dispose(); }
        }

        /// <summary>The second anvil to hammer blooms by hand on while the helve works (e250): hand=[x,y,z], else the one
        /// already in use for this batch, else the nearest other anvil hard enough for the bloom within 32 m of the helve's, free or
        /// holding this work; hand=false: none. Its forge: one within 3 m of it, else the helve's own. None: `why` says why, for
        /// the resident to say so (23.10 e469: the helve worked alone without a word, and Михаил told the player «я уже
        /// помогаю молоту руками» from the manual).</summary>
        BlockPos HandAnvil(JObject o, BlockPos helveAnvil, BlockPos forgePos, System.Func<ItemStack,bool> piece, string output, out BlockPos handForge, out string why)
        {
            handForge=null; why=null;
            if (HandOff(o))
            {
                why="hand=false: the helve alone";
                return null;
            }
            int k0=BagFind(piece);
            ItemStack sample=k0>=0 ? bag[k0].Itemstack : null;
            var sw=sample?.Collectible.GetCollectibleInterface<IAnvilWorkable>();
            int tier=sw==null ? 2 : Math.Max(2,sw.GetRequiredAnvilTier(sample));
            var list=new List<BlockPos>();
            if (o["hand"] is JArray) list.Add(IronPos(o,"hand"));
            else
            {
                if (o["_handAt"] is JArray) list.Add(IronPos(o,"_handAt"));
                var around=helveAnvil.ToVec3d().Add(.5,.5,.5);
                var near=new List<BlockPos>();
                foreach (BlockPos q in FindBlocks(around,32,6,EntityIs<BlockEntityAnvil>,32))
                    if (BlockEntityAt<BlockEntityAnvil>(q)!=null) near.Add(q);
                near.Sort((a,b)=>a.DistanceTo(helveAnvil).CompareTo(b.DistanceTo(helveAnvil)));
                list.AddRange(near);
            }
            var skipped=new List<string>();
            foreach (BlockPos q in list)
            {
                if (q.Equals(helveAnvil)) continue;
                var a=BlockEntityAt<BlockEntityAnvil>(q);
                string code=sapi.World.BlockAccessor.GetBlock(q).Code?.Path ?? "?", blocked=a==null ? null : WorkBlocked(q,ForPlayer(o));
                if (a==null) { skipped.Add("no anvil at "+P(q)); continue; }
                if (a.OwnMetalTier<tier) { skipped.Add(code+" at "+P(q)+" is too soft for "+(CodeOf(sample) ?? "the bloom")); continue; }
                if (blocked!=null) { skipped.Add(blocked); continue; }
                if (Locked(q)) { skipped.Add(code+" at "+P(q)+" is locked"); continue; }
                if (a.WorkItemStack!=null && (!piece(a.WorkItemStack) || !SmithRecipeMatches(a.SelectedRecipe,output)))
                {
                    skipped.Add(code+" at "+P(q)+" holds "+CodeOf(a.WorkItemStack)+", not my work to take off");
                    continue;
                }
                var forges=ForgesNear(q.ToVec3d().Add(.5,.5,.5),3);
                handForge=forgePos;
                foreach (BlockPos fp in forges)
                    if (WorkBlocked(fp,ForPlayer(o))==null && !Locked(fp)) { handForge=fp; break; }
                return q;
            }
            why=skipped.Count==0 ? "no other anvil within 32 m of the helve's"
                : "no anvil free for it: "+string.Join("; ",skipped.GetRange(0,Math.Min(3,skipped.Count)));
            return null;
        }

        /// <summary>The temperature a piece stays workable down to, by the game's own rule (ItemIronBloom/ItemWorkItem.CanWork):
        /// its workableTemperature, else half its melting point.</summary>
        float WorkableFrom(ItemStack st)
        {
            float melt=st.Collectible.GetMeltingPoint(sapi.World,null,new DummySlot(st));
            var attr=st.Collectible.Attributes;
            return attr!=null && attr["workableTemperature"].Exists ? attr["workableTemperature"].AsFloat(melt/2f) : melt/2f;
        }

        /// <summary>What HeatAtForge heats a piece to at this forge (with charcoal unless other fuel lies in it; bellows
        /// beside it give the forge 1.6 times its heat while worked).</summary>
        float ForgeTarget(BlockPos fp)
        {
            var f=BlockEntityAt<BlockEntityForge>(fp);
            int bellows=0;
            foreach (BlockFacing side in BlockFacing.HORIZONTALS) if (BlockEntityAt<BlockEntityBellows>(fp.AddCopy(side))!=null) bellows++;
            float max=(f==null || f.FuelSlot.Empty ? 750 : f.MaxTemperature)*(bellows>0 ? 1.6f : 1f);
            return Math.Max(760,Math.Min(1150,max-40));
        }

        /// <summary>The piece on an anvil into the bag, the hand left as it is (TakeOffAnvil puts what the hand holds into
        /// the bag first: a hot fresh bloom there merges with the cold ones and the game averages their heat — 18.10 e283,
        /// «lost the hot bloom between the forge and the helve»). A worked piece keeps its shape, so it stacks with none.</summary>
        IEnumerable<object> TakeOffToBag(BlockPos anvilPos, Action<BlockEntityAnvil> check)
        {
            Vec3d top=anvilPos.ToVec3d().Add(.5,.7,.5);
            foreach (object s in WalkTo(top,1.8)) yield return s;
            FaceTowards(top);
            var anvil=BlockEntityAt<BlockEntityAnvil>(anvilPos);
            if (anvil==null || anvil.WorkItemStack==null) yield break;
            var lying=new HashSet<long>();
            foreach (EntityItem e in GroundItems(top,3,st=>true)) lying.Add(e.EntityId);
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            if (BlockEntityAt<BlockEntityAnvil>(anvilPos)!=anvil || anvil.WorkItemStack==null) throw new TaskFail("the workpiece changed while taking it off the anvil");
            check(anvil);
            anvil.ditchWorkItemStack(null);
            foreach (EntityItem e in GroundItems(top,3,st=>true))
            {
                if (lying.Contains(e.EntityId)) continue;
                ItemStack rest=PutInBag(e.Itemstack.Clone());
                if (rest!=null) throw new TaskFail("my bag is full: the piece off the anvil at "+P(anvilPos)+" lies by it");
                e.Die(EnumDespawnReason.PickedUp);
                yield break;
            }
            throw new TaskFail("lost the piece when taking it off the anvil");
        }

        /// <summary>Into the right hand the carried piece `which` picks, then into the forge to heat by itself (loadOnly).</summary>
        IEnumerable<object> LoadForge(BlockPos fp, System.Func<ItemStack,bool> which, System.Func<ItemStack,bool> strict)
        {
            if (!Equip(which) || !strict(bot.RightHandItemSlot.Itemstack)) yield break;
            foreach (object s in HeatAtForge(fp,strict,0,true)) yield return s;
        }

        /// <summary>A heat at the bellows (HeatAtForge), learning how fast the smith's pumping heats here: rate[0] in °C/s.</summary>
        IEnumerable<object> PumpAt(BlockPos fp, System.Func<ItemStack,bool> pick, double[] rate)
        {
            var f=BlockEntityAt<BlockEntityForge>(fp);
            ItemStack was=f!=null && !f.WorkItemSlot.Empty ? f.WorkItemSlot.Itemstack : bot.RightHandItemSlot.Itemstack;
            float t0=was==null ? 20 : was.Collectible.GetTemperature(sapi.World,was);
            double s0=Seconds;
            foreach (object s in HeatAtForge(fp,pick)) yield return s;
            ItemStack hot=bot.RightHandItemSlot.Itemstack;
            double dt=Seconds-s0-2;
            if (hot!=null && dt>4)
            {
                float t1=hot.Collectible.GetTemperature(sapi.World,hot);
                if (t1>t0+50) rate[0]=Math.Max(2,0.5*rate[0]+0.5*(t1-t0)/dt);
            }
        }

        /// <summary>
        /// A batch at the helve, worked as a smith keeps the helve and a second anvil going at once (the player 18.10 e283:
        /// «заниматься параллельной деятельностью, учитывая тайминги другой деятельности»). What sets the pace, by the game's
        /// rules: the helve strikes by itself while its bloom is workable (about 90 s from 1150 °C: a hot piece loses 0.6 of
        /// its heat per game hour); a lit forge heats a piece by itself only to its own heat (750 °C with charcoal), the rest
        /// is the smith at the bellows — about 25 s from 750 °C, a minute from cold. So the helve's next bloom is pumped just
        /// in time for the one under it to cool or be done, and the time between goes to the hand: by default hammering the
        /// bloom under the helve beside it (23.10 e469: «откалывать мусор от крицы параллельно с автомолотом» —
        /// no heat or walk of its own; leaving for the bellows when the helve alone, at its own pace learnt as it goes, would
        /// finish or cool it just as the next comes out hot). With a second anvil (hand=x,y,z, or a smith order merged in):
        /// hammering the bloom there while it is hot, or heating it when the gap holds a heat and the walks, some blows and
        /// the helve's next heat after. A hot bloom that would only lie there while the smith pumps goes under the helve
        /// instead; the cold one off the helve goes back into a forge, where it keeps 750 °C for its next heat. (Before,
        /// e250: the hand's heat stood the smith 90 s at the forge while the helve's bloom went cold, then the other way round.)
        /// </summary>
        IEnumerable<object> HelveBatch(JObject o, BlockPos p, BEHelveHammer h, BlockPos anvilPos, BlockPos forgePos,
                                       System.Func<ItemStack,bool> piece, Action<BlockEntityAnvil> check, string input, string output)
        {
            var cal=sapi.World.Calendar;
            double hourSec=3600.0/Math.Max(1.0,(double)cal.SpeedOfTime*cal.CalendarSpeedMul);
            double freeRate=1500.0/hourSec;                     // °C/s a lit forge gives by itself (BlockEntityForge: 1500 an hour)
            var rate=new double[]{freeRate*1.45};              // with the bellows worked: learnt from each heat (PumpAt)
            int beforeBatch=CountCarried(Matcher("="+output)), handMade=0, heats=0, handHeats=0, moved=0, handBlows=0, helpBlows=0, helps=0;
            // The helve's own pace in voxels a second, without my blows (the wind sets it): learnt while I pump or help.
            var hOwn=new double[]{0};
            System.Action<double> learnHelve=r=>hOwn[0]=hOwn[0]<=0 ? r : 0.5*hOwn[0]+0.5*r;
            System.Func<int> all=()=>((int?)o["_n"] ?? 1)+((int?)o["_extraN"] ?? 0);
            System.Func<int> made=()=>CountCarried(Matcher("="+output))-beforeBatch;
            System.Func<ItemStack,float> temp=st=>st.Collectible.GetTemperature(sapi.World,st);
            System.Func<ItemStack,bool> inPlay=st=>st.Attributes.HasAttribute("voxels") || temp(st)>100;   // begun, not a fresh bloom
            // A hot piece loses 0.6 of its heat per game hour (CollectibleObject.GetTemperature: 120 °C × T/200), learnt as it
            // goes from the helve's bloom: coolK[0] per second.
            var coolK=new double[]{0.6/hourSec};
            System.Func<ItemStack,double> coolSec=st=>{ float t=temp(st), w=WorkableFrom(st); return t<=w ? 0 : Math.Log(t/w)/coolK[0]; };
            System.Func<float,BlockPos,double> pumpSec=(t,fp)=>Math.Max(0,ForgeTarget(fp)-t)/rate[0]+2;
            System.Func<BlockPos,ItemStack> inForge=fp=>
            {
                var f=BlockEntityAt<BlockEntityForge>(fp);
                return f==null || f.WorkItemSlot.Empty || !piece(f.WorkItemSlot.Itemstack) ? null : f.WorkItemSlot.Itemstack;
            };
            // A piece in a lit forge: up to the forge's own heat by itself, down to it if hotter.
            System.Func<float,BlockPos,double,double> later=(t0,fp,dt)=>
            {
                var f=BlockEntityAt<BlockEntityForge>(fp);
                double cap=f!=null && f.IsBurning ? f.MaxTemperature : 20;
                return t0<cap ? Math.Min(cap,t0+freeRate*dt) : Math.Max(cap,t0*Math.Exp(-coolK[0]*dt));
            };
            // Seconds from now to be at the bellows so that a piece (in the forge, or carried and put in then) is hot as
            // the helve's bloom goes cold or is done in `need` seconds.
            System.Func<double,float,BlockPos,bool,double> dueIn=(need,t0,fp,heating)=>
            {
                for (double dt=0;dt<need;dt+=1)
                    if (need-dt<=pumpSec((float)(heating ? later(t0,fp,dt) : t0),fp)+(heating ? 2 : 4)) return dt;
                return need;
            };
            // The best carried piece: a begun one, hottest first; else a fresh bloom when the batch still has one to begin.
            System.Func<bool,ItemStack> carried=fresh=>
            {
                ItemStack best=null; float bt=-1;
                var slots=new List<ItemSlot>(bag); slots.Add(bot.RightHandItemSlot);
                foreach (ItemSlot s in slots)
                {
                    if (s.Empty || !piece(s.Itemstack)) continue;
                    bool begun=inPlay(s.Itemstack);
                    if (!begun && !fresh) continue;
                    float t=(begun ? 10000 : 0)+temp(s.Itemstack);
                    if (t>bt) { bt=t; best=s.Itemstack; }
                }
                return best;
            };
            System.Func<int> carriedBegun=()=>
            {
                int k=0;
                foreach (ItemSlot s in bag) if (!s.Empty && piece(s.Itemstack) && inPlay(s.Itemstack)) k+=s.StackSize;
                if (!bot.RightHandItemSlot.Empty && piece(bot.RightHandItemSlot.Itemstack) && inPlay(bot.RightHandItemSlot.Itemstack)) k++;
                return k;
            };
            System.Func<ItemStack,bool> hotPiece=st=>piece(st) && temp(st)>=WorkableFrom(st)+40;
            System.Func<ItemStack,bool> coldBegun=st=>piece(st) && inPlay(st) && temp(st)<WorkableFrom(st)+40;

            var a1=BlockEntityAt<BlockEntityAnvil>(anvilPos);
            var top1=anvilPos.ToVec3d().Add(.5,.7,.5);
            var lying1=LyingAround(top1,4);
            BlockPos handAt=null, handForge=null;
            Vec3d top2=null;
            HashSet<long> lying2=null;
            Action<BlockEntityAnvil> check2=a=>
            {
                if (a==null) throw new TaskFail("the second anvil disappeared");
                if (a.WorkItemStack!=null && (!piece(a.WorkItemStack) || !SmithRecipeMatches(a.SelectedRecipe,output)))
                    throw new TaskFail("the second anvil holds another workpiece; left intact");
            };
            // Seconds to walk from a place to a block (a way is longer than the straight line: doors, steps). The hand's anvil
            // may be 30 m off, a walk of its own each way (23.10 e469: Михаил's second anvil 24 m from the helve, a floor up).
            System.Func<Vec3d,BlockPos,double> walkSec=(from,to)=>{ double d=from.DistanceTo(to.ToVec3d().Add(.5,.5,.5)); return d<3 ? 0 : 1.3*d/3.0+1; };
            double walk=0;                                  // between the hand's anvil and the helve's forge
            string handWhy=null;                            // why there is no hand, said to the resident
            System.Func<bool> takeHand=()=>
            {
                handAt=HandAnvil(o,anvilPos,forgePos,piece,output,out handForge,out handWhy);
                if (handAt!=null && BagFind(st=>st.Collectible.Tool==EnumTool.Hammer)<0 && !(bot.RightHandItemSlot.Itemstack?.Collectible.Tool==EnumTool.Hammer))
                {
                    handWhy="no hammer in my bag or hand (the anvil at "+P(handAt)+" would do)";
                    handAt=null;
                }
                if (handAt==null) return false;
                // A forge by the hand's anvil only if it heats iron well past workable: one without bellows stops at 750 °C
                // (18.10 e283 on the stand: the bloom came out at 750 °C and cooled after one blow).
                if (!handForge.Equals(forgePos) && (BlockEntityAt<BlockEntityForge>(handForge)?.WorkItemSlot.Empty==false && inForge(handForge)==null
                    || ForgeTarget(handForge)<ForgeTarget(forgePos)-60)) handForge=forgePos;
                o["_handAt"]=new JArray(handAt.X,handAt.Y,handAt.Z);
                o["_handForge"]=new JArray(handForge.X,handForge.Y,handForge.Z);
                top2=handAt.ToVec3d().Add(.5,.7,.5);
                lying2=LyingAround(top2,3);
                walk=walkSec(top2,forgePos);
                return true;
            };
            // The hand (23.10 e469): by default on the helve's own bloom, beside the helve — no heat and no walk of its own, so
            // each heat goes further and the bloom under the helve is done sooner. A second anvil only when named (hand=x,y,z),
            // kept from before a pause (_handAt) or asked by a smith order merged in (_handNow). hand=false: the helve alone.
            bool help=!HandOff(o);
            double noHelpUntil=0;
            if (o["hand"] is JArray || o["_handAt"]!=null) takeHand();
            if (handAt!=null)
                Progress("two anvils: the helve's and the one at "+P(handAt)+" by hand"+(handForge.Equals(forgePos) ? ", one forge for both" : ", its forge at "+P(handForge))
                    +(walk>3 ? " ("+(int)walk+" s walk from the helve's forge)" : "")
                    +"; the helve's next bloom heated just as the one under it cools, the hand works between");
            else if (o["hand"] is JArray)
                Progress("not the anvil named for the hand: "+(handWhy ?? "no anvil there"));
            if (help && HammerCarried())
                Progress("by hand beside the helve: between the heats I hammer the bloom under it with my hammer, the helve strikes it too");
            else if (help)
                Progress("no hammer in my bag: I only heat the blooms and put them under the helve, it hammers alone");

            int prevLeft=-2, hotLeft=0;
            double lastChange=Seconds, hotSince=0, started=Seconds, sampAt=0;
            float sampT=0;
            while (true)
            {
                yield return .1;                            // (a step that found nothing to do costs a tick, not a hang)
                if (Seconds-started>900+600*all()) throw new TaskFail("the helve batch takes too long; the pieces are left where they are");
                check(a1); IronAccess(anvilPos,o); IronAccess(p,o);
                if (BlockEntityAt<BEHelveHammer>(p)!=h || BlockEntityAt<BlockEntityAnvil>(anvilPos)!=a1) throw new TaskFail("helve station changed");
                // A smith order merged in on the way (Jobs.MergeIntoRunning): the hand on the side from now on.
                if (handAt==null && ((bool?)o["_handNow"] ?? false))
                {
                    o["_handNow"]=false;
                    if (takeHand()) Progress("a second hand: the next bloom by hand on the anvil at "+P(handAt)+" while the helve strikes");
                    else Progress("no hand on the side: "+(handWhy ?? "no anvil for it")+"; the helve goes on alone");
                }
                ItemStack on1=a1.WorkItemStack;
                var a2=handAt==null ? null : BlockEntityAt<BlockEntityAnvil>(handAt);
                if (handAt!=null && a2==null) { handAt=null; Progress("the second anvil is gone; the helve goes on alone"); }
                if (a2!=null) check2(a2);
                ItemStack on2=a2?.WorkItemStack;
                ItemStack in1=inForge(forgePos), inH=handForge==null || handForge.Equals(forgePos) ? null : inForge(handForge);
                int begun=(on1!=null ? 1 : 0)+(on2!=null ? 1 : 0)+(in1!=null ? 1 : 0)+(inH!=null ? 1 : 0)+carriedBegun();
                int done=made();
                o["_resumeN"]=Math.Max(1,all()-done);         // what is left if another order breaks in (Jobs.Resumption)
                bool freshOk=done+begun<all() && (BagFind(st=>piece(st) && !inPlay(st))>=0
                    || bot.RightHandItemSlot.Itemstack!=null && piece(bot.RightHandItemSlot.Itemstack) && !inPlay(bot.RightHandItemSlot.Itemstack));
                // The helve's ingot (or the hand's) picked up from around the anvils, whatever lies under the helve by now.
                if (GroundItems(top1,4,Matcher("="+output)).Exists(e=>!lying1.Contains(e.EntityId))
                    || top2!=null && GroundItems(top2,3,Matcher("="+output)).Exists(e=>!lying2.Contains(e.EntityId)))
                {
                    int had=made();
                    yield return .8;
                    foreach (object s in SweepUp(lying1,top1,4,new string[2])) yield return s;
                    if (top2!=null) foreach (object s in SweepUp(lying2,top2,3,new string[2])) yield return s;
                    lying1=LyingAround(top1,4);
                    if (top2!=null) lying2=LyingAround(top2,3);
                    if (made()>had) Progress("mechanical batch: "+Math.Min(all(),made())+"/"+all()+" "+output+" collected");
                    else { yield return 1; }
                    continue;
                }
                if (done>=all() && begun==0) break;
                if (begun==0 && !freshOk) break;            // fewer blooms than asked: told below
                bool hot1=on1!=null && a1.CanWorkCurrent;
                int vleft=on1==null ? 0 : VoxelsLeft(a1);
                if (hot1)
                {
                    if (vleft!=prevLeft) { prevLeft=vleft; lastChange=Seconds; }
                    if (Seconds-lastChange>45) throw new TaskFail(HelveReady(h,true) ?? "mechanical hammer made no progress for 45 seconds; workpiece preserved");
                    if (hotSince==0) { hotSince=Seconds; hotLeft=vleft; sampT=temp(on1); sampAt=Seconds; }
                    else if (Seconds-sampAt>=6)
                    {
                        float t=temp(on1);
                        if (t>200 && t<sampT-5) coolK[0]=0.6*coolK[0]+0.4*Math.Log(sampT/t)/(Seconds-sampAt);
                        sampT=t; sampAt=Seconds;
                    }
                }
                else { lastChange=Seconds; hotSince=0; prevLeft=-2; }
                bool hot2=on2!=null && a2.CanWorkCurrent;
                ItemStack spare=carried(freshOk);
                bool forHelve=on1!=null || in1!=null || inH!=null || spare!=null;
                // 1. The helve without a workable bloom, and one for it somewhere (a last bloom on the hand's anvil stays
                // there: nothing to heat meanwhile).
                if (!hot1 && forHelve)
                {
                    if (on1!=null) foreach (object s in TakeOffAnvil(anvilPos,check)) yield return s;
                    BlockPos ready=in1!=null && temp(in1)>=ForgeTarget(forgePos)-40 ? forgePos : inH!=null && temp(inH)>=ForgeTarget(handForge)-40 ? handForge : null;
                    BlockPos refill=null;
                    if (ready!=null)
                    {
                        foreach (object s in HeatAtForge(ready,piece)) yield return s;
                        refill=ready;
                    }
                    else if (hot2 && VoxelsLeft(a2)>15 && coolSec(on2)>=20)
                    {
                        // Under the helve rather than lying hot while I am at the bellows.
                        foreach (object s in TakeOffAnvil(handAt,check2)) yield return s;
                        moved++;
                        Progress("the hot bloom from the hand's anvil under the helve, while I heat the next");
                    }
                    else
                    {
                        BlockPos at=in1!=null ? forgePos : inH!=null ? handForge : forgePos;
                        if (in1==null && inH==null && !(bot.RightHandItemSlot.Itemstack!=null && piece(bot.RightHandItemSlot.Itemstack)))
                        {
                            ItemStack pick=carried(freshOk);
                            if (pick==null || !Equip(st=>st==pick)) { yield return 1; continue; }
                        }
                        bool fresh=freshOk;
                        foreach (object s in PumpAt(at,in1!=null || inH!=null ? piece : st=>piece(st) && (fresh || inPlay(st)),rate)) yield return s;
                        heats++;
                        refill=at;
                    }
                    foreach (object s in PlaceOnAnvil(anvilPos,output)) yield return s;
                    hotSince=0;
                    // The cold one back into the forge just emptied, to keep its heat for its next turn.
                    if (refill!=null && inForge(refill)==null && carried(false)!=null)
                        foreach (object s in LoadForge(refill,st=>st==carried(false),coldBegun)) yield return s;
                    continue;
                }
                // When the helve's bloom will be cold or done, and when to be at the bellows for its next.
                double helveRate=hot1 && hotSince>0 && Seconds-hotSince>8 && hotLeft-vleft>=3 ? (hotLeft-vleft)/(Seconds-hotSince) : 0;
                if (helveRate>0) hOwn[0]=helveRate;
                double need=!hot1 ? 1e9 : Math.Min(coolSec(on1),hOwn[0]>0 ? vleft/hOwn[0] : 1e9);
                ItemStack next=in1 ?? spare;
                double due=!hot1 || next==null ? 1e9 : dueIn(need,temp(next),forgePos,in1!=null);
                // 2. The helve's next bloom, at the bellows now (or on the way there from afar): out hot just as the one under
                // the helve goes cold.
                if (due<=0.5+walkSec(bot.ServerPos.XYZ,forgePos))
                {
                    if (in1==null)
                    {
                        ItemStack pick=spare;
                        if (!Equip(st=>st==pick)) { yield return 1; continue; }
                    }
                    bool fresh=freshOk;
                    double pumpFrom=Seconds;
                    int vFrom=vleft;
                    foreach (object s in PumpAt(forgePos,in1!=null ? piece : st=>piece(st) && (fresh || inPlay(st)),rate)) yield return s;
                    heats++;
                    // The helve alone while I was at the bellows: its own pace (done meanwhile: at least that fast).
                    if (Seconds-pumpFrom>8 && a1.WorkItemStack==on1)
                    {
                        int vNow=on1==null ? 0 : Math.Max(0,VoxelsLeft(a1));
                        if (vFrom-vNow>=3 && a1.CanWorkCurrent) learnHelve((vFrom-vNow)/(Seconds-pumpFrom));
                    }
                    else if (Seconds-pumpFrom>8 && a1.WorkItemStack==null && vFrom>0) hOwn[0]=Math.Max(hOwn[0],vFrom/(Seconds-pumpFrom));
                    foreach (object s in WalkTo(top1,1.8)) yield return s;
                    for (double until=Seconds+30;a1.WorkItemStack!=null && a1.CanWorkCurrent && Seconds<until;) yield return .25;
                    ItemStack under=a1.WorkItemStack;
                    double late=under==null || a1.CanWorkCurrent ? 0 : Math.Log(WorkableFrom(under)/Math.Max(1f,temp(under)))/coolK[0];
                    if (a1.WorkItemStack!=null) foreach (object s in TakeOffToBag(anvilPos,check)) yield return s;
                    if (!hotPiece(bot.RightHandItemSlot.Itemstack)) throw new TaskFail("lost the hot bloom between the forge and the helve");
                    if (heats<=3 || late>8) Progress("the next bloom out of the forge for the helve"+(late>1 ? " "+(int)late+" s after the one under it cooled" : " as the one under it cooled"));
                    foreach (object s in PlaceOnAnvil(anvilPos,output)) yield return s;
                    hotSince=0;
                    if (inForge(forgePos)==null && carried(false)!=null)
                        foreach (object s in LoadForge(forgePos,st=>st==carried(false),coldBegun)) yield return s;
                    continue;
                }
                // 3. The helve's forge empty: its next bloom in to heat by itself meanwhile (a fresh one up to 750 °C free).
                if (hot1 && in1==null && spare!=null)
                {
                    bool fresh=freshOk;
                    foreach (object s in LoadForge(forgePos,st=>st==spare,st=>piece(st) && (fresh || inPlay(st)))) yield return s;
                    continue;
                }
                if (handAt!=null)
                {
                    // 4. By hand while the bloom on the second anvil is hot, back at the bellows in time for the helve (the walk
                    // back counted; too little time for some blows: not there at all).
                    if (hot2 && due-walk>4)
                    {
                        double until=Seconds+due-walk;
                        int blows=0, had=CountCarried(Matcher("="+output));
                        bool shortOfMetal=false, broke=false;
                        foreach (object s in Fetch("hammer")) yield return s;
                        foreach (object s in Hammer(handAt,()=>blows++,check2,()=>shortOfMetal=true))
                        {
                            // Off to the helve when its next heat is due, its bloom went cold, or it is done with more to come.
                            if (Seconds>=until || a1.WorkItemStack!=null && !a1.CanWorkCurrent
                                || a1.WorkItemStack==null && forHelve) { broke=true; break; }
                            yield return s;
                        }
                        handBlows+=blows;
                        if (a2.WorkItemStack==null)
                        {
                            yield return .8;
                            foreach (object s in SweepUp(lying2,top2,3,new string[2])) yield return s;
                            lying2=LyingAround(top2,3);
                            int got=CountCarried(Matcher("="+output))-had;
                            handMade+=got;
                            o["_handMade"]=handMade;
                            Progress("hand-forged "+output+" x"+got+" at "+P(handAt)+" ("+handBlows+" blows by hand so far); back to the helve");
                        }
                        else if (!broke && (shortOfMetal || blows==0 && a2.CanWorkCurrent))
                        {
                            Progress("the bloom by hand at "+P(handAt)+(shortOfMetal ? " is short of metal" : " takes no blows")+"; left there, the helve goes on alone");
                            handAt=null;
                        }
                        continue;
                    }
                    // 5. A heat for the second anvil — what lies in its forge, the cold one off it or a carried one there; the
                    // bloom in the helve's forge when the hand has none of its own — when the helve's next heat still comes in
                    // time after it (or at most a few seconds late: the bloom then lies hot by the hand for the blows between,
                    // or goes under the helve).
                    ItemStack forHand=inH;
                    BlockPos heatAt=handForge;
                    if (forHand==null && in1!=null && (handForge.Equals(forgePos) || on2==null && spare==null)) { forHand=in1; heatAt=forgePos; }
                    ItemStack source=forHand ?? (on2!=null ? on2 : spare);
                    if (source!=null && !hot2)
                    {
                        double heat=pumpSec(temp(source),heatAt)+(on2!=null ? 5 : 3);
                        bool fits;
                        if (heatAt.Equals(forgePos))
                        {
                            // The helve's forge's bloom goes to the hand; the helve's next is then the cold one off the hand's
                            // anvil (or another carried), put in after and heated at once — with the walks there and back.
                            ItemStack then=on2 ?? (forHand!=null ? carried(freshOk) : null);
                            fits=walkSec(bot.ServerPos.XYZ,forgePos)+heat+2*walk+(then==null ? 0 : pumpSec(temp(then),forgePos)+4)<=need+5;
                        }
                        else fits=walkSec(bot.ServerPos.XYZ,heatAt)+heat+walk<=due+5;
                        if (fits)
                        {
                            if (on2!=null) foreach (object s in TakeOffAnvil(handAt,check2)) yield return s;
                            if (forHand==null && !(bot.RightHandItemSlot.Itemstack!=null && piece(bot.RightHandItemSlot.Itemstack)))
                            {
                                ItemStack pick=spare;
                                if (pick==null || !Equip(st=>st==pick)) { yield return 1; continue; }
                            }
                            bool fresh=freshOk;
                            foreach (object s in PumpAt(heatAt,forHand!=null ? piece : st=>piece(st) && (fresh || inPlay(st)),rate)) yield return s;
                            handHeats++;
                            foreach (object s in PlaceOnAnvil(handAt,output)) yield return s;
                            if (inForge(heatAt)==null && carried(false)!=null)
                                foreach (object s in LoadForge(heatAt,st=>st==carried(false),coldBegun)) yield return s;
                            if (handHeats==1 || handHeats%4==0)
                                Progress("heated a bloom for the second anvil ("+(int)rate[0]+" °C/s at the bellows); the helve's bloom has "+(int)Math.Max(0,need-heat)+" s left");
                            continue;
                        }
                    }
                    // 6. The hand's forge empty: a carried bloom in to heat by itself.
                    if (!handForge.Equals(forgePos) && inH==null && spare!=null && in1!=null && 2*walk+3<due)
                    {
                        bool fresh=freshOk;
                        foreach (object s in LoadForge(handForge,st=>st==spare,st=>piece(st) && (fresh || inPlay(st)))) yield return s;
                        continue;
                    }
                }
                // 7. By hand on the bloom under the helve, beside it, until its next heat is due, it cools or the two of us
                // finish it (e469: before, the smith stood by the helve two minutes of each heat, watching it).
                bool handFree=bot.RightHandItemSlot.Empty || !piece(bot.RightHandItemSlot.Itemstack);
                if (help && hot1 && handFree && Seconds>=noHelpUntil && HammerCarried())
                {
                    bool fresh=freshOk;
                    System.Func<bool> leave=()=>
                    {
                        ItemStack under=a1.WorkItemStack;
                        if (under==null || !a1.CanWorkCurrent) return true;
                        double needNow=Math.Min(coolSec(under),hOwn[0]>0 ? Math.Max(0,VoxelsLeft(a1))/hOwn[0] : 1e9);
                        ItemStack inNow=inForge(forgePos), nextNow=inNow ?? carried(fresh);
                        return nextNow!=null && dueIn(needNow,temp(nextNow),forgePos,inNow!=null)<=0.5;
                    };
                    if (!leave())
                    {
                        int blows=0, v0=vleft;
                        double helpFrom=Seconds;
                        var stat=new int[1];
                        var why=new string[1];
                        foreach (object s in HelpHelve(anvilPos,check,leave,()=>blows++,stat,why)) yield return s;
                        helpBlows+=blows;
                        int v1=a1.WorkItemStack==null ? 0 : Math.Max(0,VoxelsLeft(a1));
                        // What the helve did meanwhile, my blows taken off: its own pace with this wind.
                        if (Seconds-helpFrom>8 && v0-v1-stat[0]>=3) learnHelve((v0-v1-stat[0])/(Seconds-helpFrom));
                        hotSince=0;                         // its pace measured afresh, without my blows
                        if (blows==0) noHelpUntil=Seconds+10;
                        else if (++helps<=2 || helps%8==0)
                            Progress("hammered the bloom under the helve by hand: "+blows+" blows ("+stat[0]+" of its voxels"
                                +(a1.WorkItemStack==null ? ", it is done" : ", "+v1+" left")+"); "+helpBlows+" blows by hand beside the helve in this batch"
                                +(hOwn[0]>0 ? ", the helve alone does "+hOwn[0].ToString("0.0")+" voxels a second" : ""));
                        if (why[0]!=null)
                        {
                            noHelpUntil=Seconds+10;
                            if (!HammerCarried()) { help=false; Progress("my hammer broke: the helve goes on alone, I heat its blooms"); }
                            else if (why[0].Contains("short")) noHelpUntil=Seconds+60;
                        }
                        continue;
                    }
                }
                // 8. Nothing to do by hand now: by the helve, watching it.
                yield return 1;
            }
            int got2=made();
            job.Status="mechanical batch complete; got "+output+" x"+got2+(got2<all() ? " of "+all()+" (no more "+input+" to begin)" : "")
                +(handMade>0 ? " ("+handMade+" of them by hand while the helve worked)" : "")
                +"; "+heats+" heats for the helve"+(handHeats>0 ? ", "+handHeats+" for the second anvil, "+handBlows+" blows by hand" : "")
                +(moved>0 ? ", "+moved+" hot blooms moved under the helve" : "")
                +(helpBlows>0 ? ", "+helpBlows+" blows by hand on the blooms under the helve beside it"
                    : handBlows==0 ? ", no blows by hand"+(HandOff(o) ? " (hand=false)" : !HammerCarried() ? " (no hammer)" : "") : "")
                +(hOwn[0]>0 ? "; the helve alone does "+hOwn[0].ToString("0.0")+" voxels a second" : "")
                +" (here a bloom stays workable "+(int)(Math.Log(1150/741.0)/coolK[0])+" s from 1150 °C, the bellows heat "+(int)rate[0]+" °C/s)"
                +"; "+CarriedText();
            if (got2==0) throw new TaskFail(job.Status);
        }

        /// <summary>Each engaged clutch within 6 blocks of the hammer, nearest first: off and on again (a disengaged one is
        /// left as its owner set it). What was turned goes into `kicked`.</summary>
        IEnumerable<object> KickClutches(BlockPos near, JObject o, List<string> kicked)
        {
            var found=new List<BlockPos>();
            for (int dx=-6;dx<=6;dx++) for (int dy=-3;dy<=3;dy++) for (int dz=-6;dz<=6;dz++)
            {
                var q=near.AddCopy(dx,dy,dz);
                var c=BlockEntityAt<BEClutch>(q);
                if (c!=null && c.Engaged) found.Add(q);
            }
            found.Sort((a,b)=>((a.X-near.X)*(a.X-near.X)+(a.Y-near.Y)*(a.Y-near.Y)+(a.Z-near.Z)*(a.Z-near.Z))
                .CompareTo((b.X-near.X)*(b.X-near.X)+(b.Y-near.Y)*(b.Y-near.Y)+(b.Z-near.Z)*(b.Z-near.Z)));
            foreach (BlockPos q in found)
            {
                var clutch=BlockEntityAt<BEClutch>(q);
                if (clutch==null || !clutch.Engaged) continue;
                var at=q.ToVec3d().Add(.5,.5,.5);
                foreach (object s in WalkTo(at,1.8)) yield return s;
                IronAccess(q,o);
                if (BlockEntityAt<BEClutch>(q)!=clutch) continue;
                FaceTowards(at);
                PlayAnim("interactstatic");
                clutch.OnInteract(null);
                yield return 1.0;
                if (!clutch.Engaged) clutch.OnInteract(null);
                StopAnim("interactstatic");
                kicked.Add(P(q)+(clutch.Engaged ? "" : " (it did not engage again)"));
                yield return 1.0;
            }
        }

        IEnumerable<object> HelveSkill(JObject o, JObject productionRecord = null)
        {
            // Production cycles stay one bloom each (Production.ProductionHelve keeps its record per bloom).
            if (((string)o["action"] ?? "work") != "work" || productionRecord!=null)
            {
                foreach(object s in HelveOneSkill(o,productionRecord)) yield return s;
                yield break;
            }
            string input=(string)o["input"] ?? "ironbloom";
            // No n: every bloom carried (18.10 e283: Михаил's «helve» with no n was a batch of one, so the hand on the side
            // never began — e250's two hands work only in a batch); n=1 asks for one.
            int n=(int?)o["n"] ?? Math.Max(1, Math.Min(64, CountCarried(Matcher("="+input))));
            if(n<1 || n>64) throw new TaskFail("helve n must be 1..64");
            o["_n"]=n;
            o["_batch"]=true;                           // HelveOneSkill checks the station, then HelveBatch works the batch
            foreach(object s in HelveOneSkill(o)) yield return s;
        }

        IEnumerable<object> HelveOneSkill(JObject o, JObject productionRecord = null)
        {
            BlockPos p = IronPos(o);
            string action = (string)o["action"] ?? "work";
            for (int i = 0; i < 40 && LoadArea(p.X,p.Z,p.X,p.Z)>0; i++) yield return .25;
            IronAccess(p,o);
            if (action == "drive")
            {
                var device=sapi.World.BlockAccessor.GetBlockEntity(p)?.GetBehavior<BEBehaviorMPBase>();
                if (device==null) throw new TaskFail("no mechanical device at "+P(p));
                var tree=new Vintagestory.API.Datastructures.TreeAttribute();
                device.ToTreeAttributes(tree);
                job.Status=sapi.World.BlockAccessor.GetBlock(p).Code.ToShortString()+" at "+P(p)+"; network="+device.NetworkId
                    +"; speed="+(device.Network==null ? "none" : device.Network.Speed.ToString("0.0000"))
                    +"; gearedRatio="+device.GearedRatio+"; state="+tree.ToJsonToken();
                yield break;
            }
            if (action == "clutch")
            {
                var clutch=BlockEntityAt<BEClutch>(p);
                if (clutch==null) throw new TaskFail("no clutch at "+P(p));
                bool engaged=(bool?)o["engaged"] ?? true;
                foreach (object s in WalkTo(p.ToVec3d().Add(.5,.5,.5),1.8)) yield return s;
                IronAccess(p,o);
                if (BlockEntityAt<BEClutch>(p)!=clutch) throw new TaskFail("clutch changed");
                if (clutch.Engaged!=engaged) clutch.OnInteract(null);
                if (clutch.Engaged!=engaged) throw new TaskFail("clutch refused to engage (another clutch may control this transmission)");
                job.Status="clutch engaged="+clutch.Engaged;
                yield break;
            }
            var h = BlockEntityAt<BEHelveHammer>(p);
            if (action == "build")
            {
                string side = (string)o["side"] ?? "west";
                var facing = BlockFacing.FromCode(side);
                if (facing == null || facing.IsVertical) throw new TaskFail("side=north|south|east|west");
                var toggle = p.AddCopy(facing.Normali);
                var ap = p.AddCopy(facing.Normali.X*3,0,facing.Normali.Z*3);
                string ac = (string)o["anvil"] ?? "anvil-tinbronze";
                string tc = "woodentoggle-"+(facing.Normali.X==0 ? "we" : "ns");
                var cells = new JArray(new JArray(p.X,p.Y,p.Z,"helvehammerbase-"+side),
                    new JArray(toggle.X,toggle.Y,toggle.Z,tc), new JArray(ap.X,ap.Y,ap.Z,ac));
                foreach (JArray c in cells)
                {
                    var q = new BlockPos((int)c[0],(int)c[1],(int)c[2],0);
                    IronAccess(q,o);
                    var b = sapi.World.BlockAccessor.GetBlock(q);
                    if (b.Id != 0 && b.Code.Path != (string)c[3]) throw new TaskFail("helve construction site occupied at "+P(q));
                }
                foreach (object s in PlaceSkill(new JObject { ["cells"]=cells, ["lay"]=false, ["for"]=o["for"] })) yield return s;
                h=BlockEntityAt<BEHelveHammer>(p);
                if (h == null || BlockEntityAt<BlockEntityAnvil>(ap)==null) throw new TaskFail("helve assembly incomplete");
                var mp=sapi.World.BlockAccessor.GetBlockEntity(toggle)?.GetBehavior<BEBehaviorMPToggle>();
                if (mp==null || !mp.IsAttachedToBlock()) throw new TaskFail("toggle needs support above or below");
                if (mp.Network==null)
                {
                    var axis=facing.Normali.X==0 ? BlockFacing.EAST : BlockFacing.NORTH;
                    if (!mp.tryConnect(axis)) mp.tryConnect(axis.Opposite);
                }
                action="install";
            }
            if (h == null) throw new TaskFail("no helve hammer base at "+P(p));
            if (action == "install")
            {
                if (h.HammerStack == null)
                {
                    foreach (object s in Fetch((string)o["hammer"] ?? "helvehammer-tinbronze")) yield return s;
                    foreach (object s in WalkTo(p.ToVec3d().Add(.5,.5,.5),1.8)) yield return s;
                    IronAccess(p,o);
                    if (BlockEntityAt<BEHelveHammer>(p)!=h || h.HammerStack!=null) throw new TaskFail("hammer base changed while installing");
                    var hand=bot.RightHandItemSlot;
                    if (hand.Empty || hand.Itemstack.Collectible.FirstCodePart()!="helvehammer") throw new TaskFail("need assembled helvehammer, not just its head");
                    h.HammerStack=hand.TakeOut(1); hand.MarkDirty(); SyncGear(); h.MarkDirty(true);
                }
                job.Status="helve hammer assembled; "+(HelveReady(h,true) ?? "powered and ready");
                yield break;
            }
            var anvilPos=p.AddCopy(h.facing.Normali.X*3,0,h.facing.Normali.Z*3);
            if (action == "anvil")
            {
                // Explicit relocation of an empty anvil. Ordinary dig correctly
                // refuses all workstations; this narrow action validates both ends.
                var source=IronPos(o,"from");
                IronAccess(source,o); IronAccess(anvilPos,o);
                if (source.Equals(anvilPos)) throw new TaskFail("source is already the helve anvil position");
                var destination=BlockEntityAt<BlockEntityAnvil>(anvilPos);
                if (destination!=null)
                {
                    if (destination.OwnMetalTier<2) throw new TaskFail("helve needs a bronze or stronger anvil; destination preserved");
                    job.Status="helve anvil already installed at "+P(anvilPos)+"; source preserved";
                    yield break;
                }
                var ba=sapi.World.BlockAccessor;
                if (ba.GetBlock(anvilPos).Id!=0 || ba.GetBlock(anvilPos.DownCopy()).Id==0 || AnyoneIn(anvilPos))
                    throw new TaskFail("helve anvil destination is occupied or unsupported; source preserved");
                string code=(string)o["anvil"] ?? "anvil-tinbronze";
                var old=BlockEntityAt<BlockEntityAnvil>(source);
                if (old!=null)
                {
                    if (old.WorkItemStack!=null) throw new TaskFail("source anvil holds a workpiece; left intact");
                    if (old.OwnMetalTier<2) throw new TaskFail("source anvil is too soft for iron; left intact");
                    code=ba.GetBlock(source).Code.Path;
                    bool room=false;
                    for(int i=0;i<bag.Count;i++) if(bag[i].Empty) room=true;
                    if(!room) throw new TaskFail("free one bag slot before moving the anvil");
                    var anvilLyingBefore=LyingAround(source.ToVec3d(),5);
                    var outcome=new string[3];
                    foreach(object s in DigBlock(source,outcome,()=>
                    {
                        IronAccess(source,o); IronAccess(anvilPos,o);
                        if(BlockEntityAt<BlockEntityAnvil>(source)!=old || old.WorkItemStack!=null) return "source anvil changed; preserved";
                        if(ba.GetBlock(anvilPos).Id!=0 || ba.GetBlock(anvilPos.DownCopy()).Id==0 || AnyoneIn(anvilPos)) return "anvil destination changed; source preserved";
                        return null;
                    },false,BreakWhy.Own)) yield return s;
                    if(BlockEntityAt<BlockEntityAnvil>(source)!=null) throw new TaskFail(outcome[1]??outcome[0]??"could not lift empty anvil");
                    foreach(object s in SweepUp(anvilLyingBefore,source.ToVec3d(),5,new string[2])) yield return s;
                }
                if(CountCarried(Matcher("="+code))<1) throw new TaskFail("source removed but anvil is not carried; inspect ground before retrying");
                var anvilCells=new JArray();
                anvilCells.Add(new JArray(anvilPos.X,anvilPos.Y,anvilPos.Z,code));
                foreach(object s in PlaceSkill(new JObject { ["cells"]=anvilCells,["lay"]=false,["for"]=o["for"] })) yield return s;
                destination=BlockEntityAt<BlockEntityAnvil>(anvilPos);
                if(destination==null || destination.OwnMetalTier<2) throw new TaskFail("anvil not installed; remaining item preserved in bag or at source");
                job.Status="relocated empty "+code+" from "+P(source)+" to helve at "+P(anvilPos);
                yield break;
            }
            if (action == "status")
            {
                var a=BlockEntityAt<BlockEntityAnvil>(anvilPos);
                job.Status="helve at "+P(p)+"; anvil="+P(anvilPos)+"; "+(HelveReady(h,true) ?? "powered and ready")
                    +"; hammer="+CodeOf(h.HammerStack)+"; workpiece="+(a==null ? "no anvil" : CodeOf(a.WorkItemStack))
                    +"; voxelsLeft="+(a==null || a.WorkItemStack==null ? 0 : VoxelsLeft(a))
                    +"; temperature="+(a==null || a.WorkItemStack==null ? 0 : (int)a.WorkItemStack.Collectible.GetTemperature(sapi.World,a.WorkItemStack));
                yield break;
            }
            if (action != "work") throw new TaskFail("helve action=build|install|status|work");
            string reason=HelveReady(h,true);
            if (reason!=null && reason.Contains("no rotating"))
            {
                // An engaged transmission that lost its network (after a restart; 14.10 Михаил: «автомолот без привода»,
                // the shaft fine) runs again once its clutch is turned off and on, as a player clicks it.
                var kicked=new List<string>();
                foreach (object s in KickClutches(p,o,kicked)) yield return s;
                for (int i=0;i<12 && kicked.Count>0 && (reason=HelveReady(h,true))!=null && reason.Contains("no rotating");i++) yield return .5;
                if (reason==null) Progress("turned the clutch off and on at "+string.Join(", ",kicked)+": the hammer has power again");
                else if (kicked.Count>0) reason+="; turned the clutch off and on at "+string.Join(", ",kicked)+", still no power (no wind?)";
                else reason+="; no engaged clutch within 6 blocks (a disengaged one is the owner's choice: helve action=clutch engaged=true)";
            }
            if (reason!=null) throw new TaskFail(reason);
            IronAccess(anvilPos,o);
            var anvil=BlockEntityAt<BlockEntityAnvil>(anvilPos);
            if (anvil==null || anvil.OwnMetalTier<2) throw new TaskFail("a bronze or stronger anvil is required three blocks ahead");
            var forgePos=StationArg<BlockEntityForge>(o,"forge","forge");
            IronAccess(forgePos,o);
            string input=(string)o["input"] ?? "ironbloom", output=(string)o["output"] ?? "ingot-iron";
            var recipeCache=new Dictionary<int,bool>();
            System.Func<ItemStack,bool> piece=st=>SmithMaterialMatches(st,Matcher("="+input)) && CarriedSmithRecipeMatches(st,output,recipeCache);
            Action<BlockEntityAnvil> check=a=>
            {
                if (a==null) throw new TaskFail("anvil disappeared");
                if (a.WorkItemStack!=null && (!piece(a.WorkItemStack) || !SmithRecipeMatches(a.SelectedRecipe,output)))
                    throw new TaskFail("anvil holds another workpiece; left intact");
            };
            check(anvil);
            var forge=BlockEntityAt<BlockEntityForge>(forgePos);
            if (!forge.WorkItemSlot.Empty && !piece(forge.WorkItemSlot.Itemstack)) throw new TaskFail("forge holds another workpiece; left intact");
            var top=anvilPos.ToVec3d().Add(.5,.7,.5);
            var before=LyingAround(top,4);
            var had=Carried();
            int ingotsBefore=CountCarried(Matcher("="+output));
            foreach (object s in FetchTo("tongs",true,16)) yield return s;
            if (anvil.WorkItemStack==null && forge.WorkItemSlot.Empty && BagFind(piece)<0 && !piece(bot.RightHandItemSlot.Itemstack))
            {
                foreach (object s in Fetch("="+input)) yield return s;
                Unequip();
            }
            // A hammer from the stores near for the hand beside the helve, as a smith takes one along (23.10 e469: Михаил put
            // his away with the rest of his bag after a batch); none near: the helve alone, said so.
            if (!HandOff(o) && !HammerCarried() && (bot.RightHandItemSlot.Empty || !piece(bot.RightHandItemSlot.Itemstack)))
            {
                IEnumerator<object> it=Fetch("hammer").GetEnumerator();
                try
                {
                    while (true)
                    {
                        try { if (!it.MoveNext()) break; }
                        catch (TaskFail) { break; }
                        yield return it.Current;
                    }
                }
                finally { it.Dispose(); }
                if (bot.RightHandItemSlot.Itemstack?.Collectible.Tool==EnumTool.Hammer) Unequip();
            }
            if ((bool?)o["_batch"] ?? false)
            {
                // A batch: the helve and a second anvil by hand at once, by the timings of heats and cooling (HelveBatch).
                foreach (object s in HelveBatch(o,p,h,anvilPos,forgePos,piece,check,input,output)) yield return s;
                yield break;
            }
            int changes=0, heats=0, helped=0;
            double noHelpUntil=0;
            for (int round=0;round<8;round++)
            {
                check(anvil);
                if (anvil.WorkItemStack==null || !anvil.CanWorkCurrent)
                {
                    if (anvil.WorkItemStack!=null) foreach (object s in TakeOffAnvil(anvilPos,check)) yield return s;
                    foreach (object s in HeatAtForge(forgePos,piece)) yield return s;
                    heats++;
                    foreach (object s in PlaceOnAnvil(anvilPos,output)) yield return s;
                }
                while(anvil.WorkItemStack!=null && MetalDeficit(anvil)>0)
                    foreach(object s in AddSmithMetal(anvilPos,forgePos,check,()=>{})) yield return s;
                int previous=VoxelsLeft(anvil);
                double lastChange=Seconds, until=Seconds+600;
                while (anvil.WorkItemStack!=null && anvil.CanWorkCurrent && Seconds<until)
                {
                    check(anvil); IronAccess(anvilPos,o); IronAccess(p,o);
                    if (BlockEntityAt<BEHelveHammer>(p)!=h || BlockEntityAt<BlockEntityAnvil>(anvilPos)!=anvil) throw new TaskFail("helve station changed");
                    int left=VoxelsLeft(anvil);
                    if (left!=previous)
                    {
                        changes++; previous=left; lastChange=Seconds;
                        if (changes%10==1) Progress("mechanical hammer: "+left+" voxels left (native powered strikes)");
                    }
                    if (Seconds-lastChange>45) throw new TaskFail(HelveReady(h,true) ?? "mechanical hammer made no progress for 45 seconds; workpiece preserved");
                    // By hand beside the helve while its piece is hot, as in a batch (e469).
                    if (!HandOff(o) && Seconds>=noHelpUntil && HammerCarried() && (bot.RightHandItemSlot.Empty || !piece(bot.RightHandItemSlot.Itemstack)))
                    {
                        int blows=0;
                        var stat=new int[1];
                        var why=new string[1];
                        if (helped==0) Progress("by hand beside the helve: I hammer the piece under it with my hammer, the helve strikes it too");
                        foreach (object s in HelpHelve(anvilPos,check,()=>Seconds>=until,()=>blows++,stat,why)) yield return s;
                        helped+=blows;
                        if (blows==0 || why[0]!=null) noHelpUntil=Seconds+10;
                        if (blows>0) { lastChange=Seconds; previous=anvil.WorkItemStack==null ? 0 : VoxelsLeft(anvil); }
                        continue;
                    }
                    yield return 1;
                }
                if (anvil.WorkItemStack==null) break;
                if (anvil.CanWorkCurrent) throw new TaskFail("mechanical hammer timed out; workpiece preserved");
                Progress("bloom cooled; reheat and resume mechanical hammer");
            }
            if (anvil.WorkItemStack!=null) throw new TaskFail("bloom still unfinished after reheating; preserved on anvil");
            if(productionRecord!=null)
            {
                productionRecord["phase"]="collecting";
                productionRecord["outputBefore"]=ingotsBefore;
                SaveProduction(productionRecord);
            }
            yield return .8;
            foreach (object s in SweepUp(before,top,4,new string[2])) yield return s;
            if (CountCarried(Matcher("="+output))<=ingotsBefore)
                throw new TaskFail("no new "+output+" collected; inspect the anvil and ground, free bag space before retrying");
            job.Status="mechanical bloom refining complete; "+changes+" observed voxel changes, "+heats+" heats"
                +(helped>0 ? ", "+helped+" blows by hand beside the helve" : ", no blows by hand"+(HandOff(o) ? " (hand=false)" : !HammerCarried() ? " (no hammer)" : ""))
                +"; got "+Gained(had)+"; "+CarriedText();
        }
    }
}
