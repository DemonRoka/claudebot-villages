using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Building from a plan file (claudebot/house.py writes one): `build plan=house` reads claudebots/N/plans/house.json
    /// (every bot, bot 1 too), sets its cells with the ordinary build, then the door and the bed, the two things a
    /// plan cannot set cell by cell. A door is set as a player sets it: the block, its leaf turned to whoever sets it,
    /// the upper part; a bed as its head and feet, facing the way the plan says.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static MethodInfo doorSetup;        // BEBehaviorDoor.SetupRotationsAndColSelBoxes(bool), internal

        string PlansDir => Path.Combine(Path.GetDirectoryName(InDir), "plans");

        JObject LoadPlan(string name)
        {
            if (string.IsNullOrEmpty(name) || name.IndexOfAny(new[] { '/', '\\', ':' }) >= 0) throw new TaskFail("plan=name (a file in my plans folder)");
            string path = Path.Combine(PlansDir, name.EndsWith(".json") ? name : name + ".json");
            if (!File.Exists(path)) throw new TaskFail("no plan " + name + " (" + path + "); house.py writes one");
            try
            {
                return JObject.Parse(File.ReadAllText(path));
            }
            catch (Exception e)
            {
                throw new TaskFail("the plan " + name + " is broken: " + e.Message);
            }
        }

        const int BlockedCellsOk = 3;       // cells in the way a plan's building is done without (or 5% of its cells)

        static BlockPos PosOf(JToken t) => t is JArray a && a.Count >= 3 ? new BlockPos((int)a[0], (int)a[1], (int)a[2], 0) : null;

        // Variant groups that only turn a block (or snow it over); the rest of the code says what it is made of.
        // "position": a lantern's (and a crystal's) side, chosen by the face it is hung on — one lantern-small in the bag
        // whatever its code says (24.11 «Проба» №10: «ran out of lantern-small-east» with a lantern-small-up in the bag).
        static readonly string[] TurningVariants = { "side", "orientation", "rotation", "rot", "horizontalorientation", "verticalorientation",
            "facing", "cover", "dir", "direction", "position" };

        /// <summary>Whether two blocks are one thing turned differently: the same kind and every non-turning variant alike.</summary>
        static bool SameButTurned(Block a, Block b)
        {
            if (a == null || b == null || a.Code == null || b.Code == null) return false;
            if (a == b) return true;
            if (a.Code.Domain != b.Code.Domain || a.FirstCodePart() != b.FirstCodePart()) return false;
            if (a.Variant == null || b.Variant == null || a.Variant.Count != b.Variant.Count) return false;
            foreach (var kv in b.Variant)
            {
                if (Array.IndexOf(TurningVariants, kv.Key) >= 0) continue;
                string other;
                if (!a.Variant.TryGetValue(kv.Key, out other) || other != kv.Value) return false;
            }
            return true;
        }

        /// <summary>build plan=name: the cells of the plan file, then its door and bed.</summary>
        IEnumerable<object> PlanSkill(JObject o)
        {
            string name = (string)o["plan"];
            JObject plan = LoadPlan(name);
            var sub = new JObject();
            foreach (var kv in o) if (kv.Key != "plan") sub[kv.Key] = kv.Value;
            sub["cells"] = plan["cells"];
            if (sub["replace"] == null && plan["replace"] != null) sub["replace"] = plan["replace"];      // a floor in place of the ground
            string built = null;
            var planCells = plan["cells"] as JArray;
            bool hasCells = planCells != null && planCells.Count > 0;      // (a door's or a fixture's plan has none)
            lastPlaceLeft = -1;
            lastPlaceBlocked = 0;
            lastPlaceStand = 0;
            lastPlaceBlockedAt = new List<string>();
            IEnumerator<object> run = PlaceSkill(sub).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!run.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    built = f.Message;
                    break;
                }
                yield return run.Current;
            }
            // The cells stand only when none is left and none was skipped for something in the way: a build that stopped
            // short is no «done» (18.11 «Проба» e214: «placed 0 of 66, 6 were there already, 60 left; stopped: I ran out of
            // stonepath-free» came back done, the resident told the overseer the coop was built, and nothing stood there).
            // A few cells taken for good by a foreign block (a boulder, a tree, another's block; no replace) while every other
            // cell stands: done, with those cells named — not «not finished» for ever, the same failure each look.
            int blockedOk = hasCells ? Math.Max(BlockedCellsOk, planCells.Count * 5 / 100) : 0;
            bool fewBlocked = lastPlaceBlocked > 0 && lastPlaceBlocked <= blockedOk && lastPlaceStand > 0;
            bool cellsStand = !hasCells || (built == null && lastPlaceLeft == 0 && (lastPlaceBlocked == 0 || fewBlocked));
            if (built == null) built = job.Status;
            if (cellsStand && fewBlocked)
                built += "; done except " + lastPlaceBlocked + " cell" + (lastPlaceBlocked == 1 ? "" : "s") + " in the way: "
                    + string.Join(", ", lastPlaceBlockedAt.ToArray());
            string forPlayer = ForPlayer(o);
            string doorNote = null, bedNote = null;
            // The door and the bed: a walk that fails on the way to them is a note, not the end of the whole build.
            var door = plan["door"] as JObject;
            if (door != null)
            {
                var outcome = new string[3];
                BlockPos stand = PosOf(door["stand"]);
                IEnumerator<object> put = PutDoor(PosOf(door["at"]), (string)door["code"] ?? "door-crude",
                    stand == null ? null : new Vec3d(stand.X + 0.5, stand.Y, stand.Z + 0.5), forPlayer, outcome).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!put.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        outcome[0] = f.Message;
                        break;
                    }
                    yield return put.Current;
                }
                doorNote = outcome[2] ?? outcome[0];
            }
            var bed = plan["bed"] as JObject;
            if (bed != null)
            {
                var outcome = new string[3];
                IEnumerator<object> put = PutBed(PosOf(bed["head"]), PosOf(bed["feet"]), (string)bed["code"] ?? "bed-hay", (string)bed["side"] ?? "north",
                    forPlayer, outcome).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!put.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        outcome[0] = f.Message;
                        break;
                    }
                    yield return put.Current;
                }
                bedNote = outcome[2] ?? outcome[0];
            }
            // Wattle walls daubed (Daub.cs): only once every cell is in, so the daub goes on whole walls.
            string daubNote = null;
            if (plan["daub"] is JArray daubCells && daubCells.Count > 0 && !(built ?? "").Contains(" left"))
            {
                var dsub = new JObject { ["cells"] = daubCells };
                if (o["for"] != null) dsub["for"] = o["for"];
                IEnumerator<object> run2 = DaubSkill(dsub).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!run2.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        daubNote = f.Message;
                        break;
                    }
                    yield return run2.Current;
                }
                if (daubNote == null) daubNote = job.Status;
            }
            job.Status = "plan " + name + ": " + built + (doorNote != null ? "; door: " + doorNote : "") + (bedNote != null ? "; bed: " + bedNote : "")
                + (daubNote != null ? "; daub: " + daubNote : "");
            // Its door and bed are the building's too (as the routine's HUT_DONE reads them): set, or there already.
            System.Func<string, bool> fixtureIn = n => n == null || n.StartsWith("placed") || n.StartsWith("already");
            if (!cellsStand || !fixtureIn(doorNote) || !fixtureIn(bedNote))
                throw new TaskFail(job.Status + (cellsStand ? "" : "; the building is not finished"));
        }

        /// <summary>
        /// To a place on the ground from which a cell is within reach, as a player sets a roof from below it or from inside
        /// the house: a free spot up to 4 blocks aside and 6 below, not a cell the plan is still to fill, nearest first,
        /// those with a way there tried first.
        /// </summary>
        IEnumerable<object> StandWithin(BlockPos p, HashSet<long> open)
        {
            var centre = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
            Vec3d me = bot.ServerPos.XYZ;
            var spots = new List<Vec3d>();
            for (int dx = -4; dx <= 4; dx++)
            {
                for (int dz = -4; dz <= 4; dz++)
                {
                    for (int dy = -6; dy <= 1; dy++)
                    {
                        var f = new BlockPos(p.X + dx, p.Y + dy, p.Z + dz, 0);
                        if (!Standable(f)) continue;
                        if (open != null && (open.Contains(Key(f)) || open.Contains(Key(f.UpCopy())))) continue;
                        var feet = new Vec3d(f.X + 0.5, f.Y, f.Z + 0.5);
                        if (EyeAt(feet).DistanceTo(centre) > PlaceReach - 0.4) continue;
                        spots.Add(feet);
                    }
                }
            }
            spots.Sort((a, b) => a.DistanceTo(me).CompareTo(b.DistanceTo(me)));
            var tried = 0;
            foreach (Vec3d s in spots)
            {
                if (++tried > 6) break;
                if (me.DistanceTo(s) > 1.6 && !PathExists(me, s, 0)) continue;
                IEnumerator<object> walk = WalkTo(s, 0.5).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;
                    }
                    yield return walk.Current;
                }
                if (EyeAt(bot.ServerPos.XYZ).DistanceTo(centre) <= PlaceReach) yield break;
                me = bot.ServerPos.XYZ;
            }
        }

        /// <summary>To a spot within reach of a cell (stand, if given and free), as a player steps up to set something.</summary>
        IEnumerable<object> ComeToSet(BlockPos p, Vec3d stand)
        {
            var mid = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
            if (stand != null && EyeAt(bot.ServerPos.XYZ).DistanceTo(mid) > 3.2)
            {
                IEnumerator<object> walk = WalkTo(stand, 0.6).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;
                    }
                    yield return walk.Current;
                }
            }
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(mid) > 3.2)
            {
                foreach (object s in ReachFor(p)) yield return s;
            }
        }

        /// <summary>Something for the hand, from the bag, the ground or the chests nearby; whether one is in hand now.</summary>
        IEnumerable<object> InHand(System.Func<ItemStack, bool> match, bool[] ok)
        {
            if (CountCarried(match) == 0)
            {
                var got = new int[1];
                foreach (object s in GatherSome(match, 1, got)) yield return s;
            }
            ok[0] = Equip(match);
        }

        /// <summary>
        /// A door set as a player sets one: the doorway clear (the door's height), the door in hand, the block, its leaf
        /// turned to the setter (as BEBehaviorDoor.OnBlockPlaced does from the player's position), the upper part.
        /// outcome: [0] why not, [2] "placed" / "already".
        /// </summary>
        IEnumerable<object> PutDoor(BlockPos at, string code, Vec3d stand, string forPlayer, string[] outcome)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block door = at == null ? null : sapi.World.GetBlock(new AssetLocation(code.Contains(":") ? code : "game:" + code));
            BlockBehaviorDoor bh = door == null ? null : door.GetBehavior<BlockBehaviorDoor>();
            if (door == null || bh == null) { outcome[0] = "no such door: " + code; yield break; }
            if (ba.GetBlock(at).Id == door.Id) { outcome[2] = "already there"; yield break; }
            string why = WorkBlocked(at, forPlayer);
            if (why != null) { outcome[0] = why.Replace("may not dig", "may not build"); yield break; }
            for (int i = 0; i < Math.Max(1, bh.height); i++)
            {
                BlockPos c = at.UpCopy(i);
                Block b = ba.GetBlock(c);
                if (b.Id != 0 && !b.IsReplacableBy(door)) { outcome[0] = "the doorway at " + P(c) + " is not clear (" + b.Code.ToShortString() + ")"; yield break; }
            }
            System.Func<ItemStack, bool> isDoor = st => st != null && st.Collectible == door;
            var ok = new bool[1];
            foreach (object s in InHand(isDoor, ok)) yield return s;
            if (!ok[0]) { outcome[0] = "need a " + code + " (" + CarriedText() + ")"; yield break; }
            foreach (object s in ComeToSet(at, stand)) yield return s;
            if (AnyoneIn(at) || AnyoneIn(at.UpCopy())) { outcome[0] = "someone stands in the doorway"; yield break; }
            var mid = new Vec3d(at.X + 0.5, at.Y + 0.5, at.Z + 0.5);
            FaceTowards(mid);
            PlayAnim("interactstatic");
            yield return 0.35;
            StopAnim("interactstatic");
            ba.SetBlock(door.BlockId, at);
            BlockEntity be = ba.GetBlockEntity(at);
            BEBehaviorDoor dh = be == null ? null : be.GetBehavior<BEBehaviorDoor>();
            if (dh != null)
            {
                // The blueprint's stand determines the doorway axis. ComeToSet can already be within reach
                // beside a jamb; using that incidental position turns the leaf across the intended passage.
                Vec3d facingFrom = stand ?? bot.ServerPos.XYZ;
                double ax = facingFrom.X - (at.X + 0.5), az = facingFrom.Z - (at.Z + 0.5);
                dh.RotateYRad = (float)(Math.Round(Math.Atan2(ax, az) / (Math.PI / 2)) * (Math.PI / 2));
                if (doorSetup == null) doorSetup = typeof(BEBehaviorDoor).GetMethod("SetupRotationsAndColSelBoxes", BindingFlags.NonPublic | BindingFlags.Instance);
                if (doorSetup != null) doorSetup.Invoke(dh, new object[] { true });
                be.MarkDirty(true);
            }
            bh.placeMultiblockParts(sapi.World, at);
            ItemSlot hand = bot.RightHandItemSlot;
            if (!hand.Empty && isDoor(hand.Itemstack))
            {
                hand.TakeOut(1);
                hand.MarkDirty();
                SyncGear();
            }
            sapi.World.PlaySoundAt(new AssetLocation("game:sounds/block/planks"), mid.X, mid.Y, mid.Z, null, true, 24, 1f);
            yield return 0.3;
            outcome[2] = "placed at " + P(at);
        }

        /// <summary>
        /// A bed as a player sets one: the feet where it is set, the head one step on (the way the bed points), both
        /// parts named for the side the bed faces (BlockBed.TryPlaceBlock). material: bed-hay, bed-wood, bed-woodaged...
        /// </summary>
        IEnumerable<object> PutBed(BlockPos head, BlockPos feet, string material, string side, string forPlayer, string[] outcome)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (head == null || feet == null) { outcome[0] = "the plan's bed has no head or feet"; yield break; }
            Block headB = sapi.World.GetBlock(new AssetLocation("game:" + material + "-head-" + side));
            Block feetB = sapi.World.GetBlock(new AssetLocation("game:" + material + "-feet-" + side));
            if (headB == null || feetB == null || !(headB is BlockBed)) { outcome[0] = "no such bed: " + material + "-head-" + side; yield break; }
            if (ba.GetBlock(head).Id == headB.Id && ba.GetBlock(feet).Id == feetB.Id) { outcome[2] = "already there"; yield break; }
            foreach (BlockPos c in new[] { head, feet })
            {
                string why = WorkBlocked(c, forPlayer);
                if (why != null) { outcome[0] = why.Replace("may not dig", "may not build"); yield break; }
                Block b = ba.GetBlock(c);
                if (b.Id != 0 && !b.IsReplacableBy(headB)) { outcome[0] = "no room for the bed at " + P(c) + " (" + b.Code.ToShortString() + ")"; yield break; }
            }
            string prefix = material + "-";
            System.Func<ItemStack, bool> isBed = st => st != null && st.Collectible is BlockBed && st.Collectible.Code.Path.StartsWith(prefix);
            var ok = new bool[1];
            foreach (object s in InHand(isBed, ok)) yield return s;
            if (!ok[0]) { outcome[0] = "need a " + material + " (" + CarriedText() + ")"; yield break; }
            foreach (object s in ComeToSet(feet, null)) yield return s;
            if (AnyoneIn(head) || AnyoneIn(feet)) { outcome[0] = "someone stands where the bed goes"; yield break; }
            var mid = new Vec3d(feet.X + 0.5, feet.Y + 0.3, feet.Z + 0.5);
            FaceTowards(mid);
            PlayAnim("interactstatic");
            yield return 0.35;
            StopAnim("interactstatic");
            ba.SetBlock(headB.BlockId, head);
            ba.SetBlock(feetB.BlockId, feet);
            ItemSlot hand = bot.RightHandItemSlot;
            if (!hand.Empty && isBed(hand.Itemstack))
            {
                hand.TakeOut(1);
                hand.MarkDirty();
                SyncGear();
            }
            sapi.World.PlaySoundAt(new AssetLocation("game:sounds/block/cloth"), mid.X, mid.Y, mid.Z, null, true, 24, 1f);
            yield return 0.3;
            outcome[2] = "placed, head at " + P(head);
        }
    }
}
