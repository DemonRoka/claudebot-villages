using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Datastructures;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.API.Util;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Things: the bag, the hands, items lying around and in chests. "what" in orders is a tool kind
    /// (axe, hoe, hammer, tongs, pickaxe, shovel, knife, saw, scythe, shears, chisel...) or a part of an
    /// item code (log, stick, ironbloom, ingot-iron...), or "all".
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation CollectSound = new AssetLocation("game:sounds/player/collect");
        static readonly AssetLocation ThrowSound = new AssetLocation("game:sounds/player/throw");

        string PieVariant(ItemStack st)
        {
            if (!(st?.Collectible is BlockPie pie) || st.Collectible.Code.Path != "pie-perfect" || st.Attributes.GetAsInt("pieSize",0) != 4) return null;
            var contents = pie.GetContents(sapi.World, st);
            if (contents == null || contents.Length < 5) return null;
            string filling = contents[1]?.Collectible?.Code?.Path;
            if (filling == null || filling == "rot") return null;
            for (int i=2;i<=4;i++) if (contents[i]?.Collectible?.Code?.Path != filling) return null;
            return "pie-perfect~" + filling;
        }

        System.Func<ItemStack, bool> Matcher(string what)
        {
            if (string.IsNullOrEmpty(what) || what == "all") return st => st != null;
            if (what.TrimStart('=').StartsWith("pie-perfect~", StringComparison.Ordinal) && !what.Contains("|"))
                return st => PieVariant(st) == what.TrimStart('=');
            // "=code": exactly that item (a skill storing "flint" must not take the flint knife and axe along).
            if (what.StartsWith("=") && what.Length > 1)
            {
                string exact = what.Substring(1).ToLowerInvariant();
                return st => st != null && st.Collectible.Code != null && st.Collectible.Code.ToShortString().ToLowerInvariant() == exact;
            }
            if (what.Contains("|"))
            {
                var any = new List<System.Func<ItemStack, bool>>();
                foreach (string part in what.Split('|')) if (part.Trim().Length > 0) any.Add(Matcher(part.Trim()));
                return st =>
                {
                    foreach (var m in any) if (m(st)) return true;
                    return false;
                };
            }
            EnumTool tool;
            if (Enum.TryParse(what, true, out tool) && !char.IsDigit(what[0]))
            {
                // Prospecting picks also say Pickaxe, and they need a player.
                return st => st != null && st.Collectible.Tool == tool && !st.Collectible.Code.Path.StartsWith("prospectingpick");
            }
            string low = what.ToLowerInvariant();
            return st => st != null && st.Collectible.Code != null && st.Collectible.Code.ToShortString().ToLowerInvariant().Contains(low);
        }

        /// <summary>
        /// Testing only (sandbox): makes an item appear on the ground, or in a container with "into": [x,y,z]; "attrs": {...}
        /// gives it attributes as an itemstack in the game's JSON (a cutting's "traits", for the panel's tip).
        /// </summary>
        string DebugItem(JObject o)
        {
            string code = (string)o["code"] ?? (string)o["text"];
            if (code == null) throw new TaskFail("code=...");
            AssetLocation loc = new AssetLocation(code.Contains(":") ? code : "game:" + code);
            CollectibleObject c = (CollectibleObject)sapi.World.GetItem(loc) ?? sapi.World.GetBlock(loc);
            if (c == null) throw new TaskFail("no such item or block: " + loc);
            var st = new ItemStack(c, (int?)o["n"] ?? 1);
            if (o["attrs"] is JObject attrs && new Vintagestory.API.Datastructures.JsonObject(attrs).ToAttribute()
                is Vintagestory.API.Datastructures.ITreeAttribute given)
            {
                foreach (var kv in given) st.Attributes[kv.Key] = kv.Value;
            }
            if (((bool?)o["rotten"] ?? false) && c is BlockContainer bc)
            {
                bc.SetContents(st, new[] { new ItemStack(sapi.World.GetItem(new AssetLocation("game:rot")), 2) });   // a bowl of rot (Rinse.cs)
            }
            if (o["into"] is JArray a)
            {
                var p = new BlockPos((int)a[0], (int)a[1], (int)a[2], 0);
                var be = sapi.World.BlockAccessor.GetBlockEntity(p) as BlockEntityContainer;
                if (be == null) throw new TaskFail("no container at " + P(p));
                var src = new DummySlot(st);
                for (int i = 0; i < be.Inventory.Count && !src.Empty; i++) src.TryPutInto(sapi.World, be.Inventory[i], src.StackSize);
                be.MarkDirty(true);
                return "put into " + P(p);
            }
            Vec3d at = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o)
                : bot.ServerPos.XYZ.Add(Math.Sin(bot.ServerPos.Yaw) * 3, 0.5, Math.Cos(bot.ServerPos.Yaw) * 3);
            sapi.World.SpawnItemEntity(st, at);
            return "spawned " + loc + " x" + st.StackSize + " at " + P(at);
        }

        /// <summary>Testing only (sandbox): sets a block (with its block entity) at x,y,z.</summary>
        string DebugBlock(JObject o)
        {
            // cells=[[x,y,z,"code"],...]: a stretch of land copied block by block in one order (22.10 eng-goto: Клод's working
            // and its way up, thousands of blocks of the live world, rebuilt in a sandbox).
            if (o["cells"] is JArray cells)
            {
                int set = 0;
                foreach (JToken t in cells)
                {
                    Block cb = sapi.World.GetBlock(new AssetLocation((string)t[3]));
                    if (cb == null) continue;
                    var cp = new BlockPos((int)t[0], (int)t[1], (int)t[2], 0);
                    sapi.World.BlockAccessor.SetBlock(cb.BlockId, cp);
                    sapi.World.BlockAccessor.MarkBlockDirty(cp);
                    set++;
                }
                return "set " + set + " of " + cells.Count + " cells";
            }
            string code = (string)o["code"] ?? (string)o["text"];
            if (code == null) throw new TaskFail("code=...");
            Block b = sapi.World.GetBlock(new AssetLocation(code.Contains(":") ? code : "game:" + code));
            if (b == null) throw new TaskFail("no such block: " + code);
            Vec3d v = TargetOf(o);
            var p = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
            sapi.World.BlockAccessor.SetBlock(b.BlockId, p);
            sapi.World.BlockAccessor.MarkBlockDirty(p);
            // rot=<radians> [opened=true]: a door turned as one in the save (15.11 e143, a door set turned a quarter).
            BlockEntity dbe = sapi.World.BlockAccessor.GetBlockEntity(p);
            BEBehaviorDoor ddh = dbe == null ? null : dbe.GetBehavior<BEBehaviorDoor>();
            if (ddh != null && o["rot"] != null)
            {
                var t = new TreeAttribute();
                dbe.ToTreeAttributes(t);
                t.SetFloat("rotateYRad", (float)o["rot"]);
                t.SetBool("opened", (bool?)o["opened"] ?? false);
                dbe.FromTreeAttributes(t, sapi.World);
                MethodInfo setup = typeof(BEBehaviorDoor).GetMethod("SetupRotationsAndColSelBoxes", BindingFlags.NonPublic | BindingFlags.Instance);
                if (setup != null) setup.Invoke(ddh, new object[] { false });
                BlockBehaviorDoor dbh = b.GetBehavior<BlockBehaviorDoor>();
                if (dbh != null) dbh.placeMultiblockParts(sapi.World, p);
                dbe.MarkDirty(true);
                return "set " + b.Code + " at " + P(p) + " turned " + ddh.RotateYRad + (ddh.Opened ? ", open" : ", shut");
            }
            return "set " + b.Code + " at " + P(p) + (dbe != null ? " (with block entity)" : "");
        }

        // ---- bag ----

        /// <summary>Puts as much of the stack as fits into the bag (merging first); returns what is left.</summary>
        ItemStack PutInBag(ItemStack stack)
        {
            var src = new DummySlot(stack);
            for (int i = 0; i < bag.Count && !src.Empty; i++)
            {
                // Onto a stack of the same as a player drags it (14.10: three stacks of turnips 5+6+14 in Ждана's bag —
                // the game's automatic merge keeps food of other freshness apart; a direct one averages it).
                if (!bag[i].Empty && bag[i].Itemstack.Collectible == src.Itemstack.Collectible) MergeOnto(src, bag[i], src.StackSize);
            }
            for (int i = 0; i < bag.Count && !src.Empty; i++)
            {
                // No more than a stack per place, as in a player's inventory (an empty slot would take any amount).
                if (bag[i].Empty) src.TryPutInto(sapi.World, bag[i], Math.Min(src.StackSize, Math.Max(1, src.Itemstack.Collectible.MaxStackSize)));
            }
            SaveBag();
            return src.Empty ? null : src.Itemstack;
        }

        /// <summary>
        /// What a sweep leaves lying — a pickup with nothing named, the walk over things, the sweep after a dig or a felling:
        /// flowers; loose earth, gravel, sand, stones and tree seeds that would take one of the last two places of the bag
        /// (onto a stack of the same they go). 25.10 «Железный Брод»: bags 16/16 of catmint, horsetail, soil and pine seeds,
        /// and a give of strawberries to a hungry neighbour — «bag is full: nothing handed over». Tree seeds are no more left
        /// past four carried (25.10: «семечки лучше не выбрасывать, а сажать» — the residents plant them, bagjunk.py,
        /// woodcutter.py). Named, all of it is taken.
        /// </summary>
        bool SweepSkips(ItemStack st)
        {
            string c = st?.Collectible?.Code?.Path;
            if (c == null || bag == null) return false;
            if (c.StartsWith("flower-")) return true;
            if (!(c.StartsWith("soil-") || c.StartsWith("gravel-") || c.StartsWith("sand-") || c.StartsWith("stone-")
                  || c.StartsWith("forestfloor") || c.StartsWith("peat-") || c.StartsWith("treeseed-")))
                return false;
            for (int i = 0; i < bag.Count; i++)
                if (!bag[i].Empty && bag[i].Itemstack.Collectible == st.Collectible
                    && bag[i].Itemstack.StackSize < bag[i].Itemstack.Collectible.MaxStackSize) return false;
            return FreeSlots() <= 2;
        }

        /// <summary>Earth, sand and gravel as loose blocks (and the forest floor): nobody's stock, what a dig leaves.</summary>
        static bool LooseEarth(ItemStack st)
        {
            string c = st?.Collectible?.Code?.Path;
            return c != null && (c.StartsWith("soil-") || c.StartsWith("gravel-") || c.StartsWith("sand-") || c.StartsWith("forestfloor"));
        }

        int BagFind(System.Func<ItemStack, bool> match)
        {
            for (int i = 0; i < bag.Count; i++)
            {
                if (!bag[i].Empty && match(bag[i].Itemstack)) return i;
            }
            return -1;
        }

        int CountCarried(System.Func<ItemStack, bool> match)
        {
            int n = 0;
            for (int i = 0; i < bag.Count; i++)
            {
                if (!bag[i].Empty && match(bag[i].Itemstack)) n += bag[i].StackSize;
            }
            if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) n += bot.RightHandItemSlot.StackSize;
            if (!bot.LeftHandItemSlot.Empty && match(bot.LeftHandItemSlot.Itemstack)) n += bot.LeftHandItemSlot.StackSize;
            return n;
        }

        /// <summary>
        /// Things a bot must never hold in its working (right) hand: their game code takes the holder for a player — the
        /// body calls it every tick (EntityPlayerBot.HandleHandAnimations) and it throws a NullReference each time
        /// (20.10 live: Ратибор with a worm grunter, «Exception while ticking entity» 20 times a second, server ticks 1–2 s).
        /// ItemWormGrunter and ItemCrowbar (GetHeldTpUseAnimation: (forEntity as EntityPlayer).Controls / .BlockSelection),
        /// ItemHackingSpear (GetHeldTpHitAnimation: (byEntity as EntityPlayer).Player). The left hand is safe: only its idle
        /// animation is asked, which these leave to the game's base. docs/game-facts.md.
        /// </summary>
        static bool PlayerOnlyInHand(ItemStack st) =>
            st != null && (st.Collectible is ItemWormGrunter || st.Collectible is ItemCrowbar || st.Collectible is ItemHackingSpear);

        /// <summary>
        /// Such a thing out of the right hand at once (TickJobs, PrepareBody): into the bag; no room — into the left hand
        /// (what is there to the right, if that is safe), else at its feet. True when it moved something.
        /// </summary>
        bool KeepWorkingHandSafe()
        {
            if (bot == null || bag == null) return false;
            ItemSlot hand = bot.RightHandItemSlot;
            if (hand == null || hand.Empty || !PlayerOnlyInHand(hand.Itemstack)) return false;
            string code = CodeOf(hand.Itemstack);
            ItemStack rest = PutInBag(hand.TakeOutWhole());
            string where = "into the bag";
            if (rest != null)
            {
                ItemSlot left = bot.LeftHandItemSlot;
                if (left.Empty)
                {
                    left.Itemstack = rest;
                    where = "into the left hand (the bag is full)";
                }
                else if (!PlayerOnlyInHand(left.Itemstack))
                {
                    hand.Itemstack = left.TakeOutWhole();
                    left.Itemstack = rest;
                    where = "into the left hand, what was there into the right (the bag is full)";
                }
                else
                {
                    sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                    where = "on the ground at my feet (bag and hands full)";
                }
                left.MarkDirty();
            }
            hand.MarkDirty();
            SaveBag();
            SyncGear();
            Log(code + " out of the right hand " + where + ": the game's code for it takes the holder for a player and fails every tick of a bot");
            return true;
        }

        /// <summary>Takes something from the bag into the right hand (what was there goes into the bag); never a thing of PlayerOnlyInHand.</summary>
        bool Equip(System.Func<ItemStack, bool> anyMatch)
        {
            System.Func<ItemStack, bool> match = st => anyMatch(st) && !PlayerOnlyInHand(st);
            ItemSlot hand = bot.RightHandItemSlot;
            if (!hand.Empty && match(hand.Itemstack)) return true;
            int i = BagFind(match);
            if (i < 0)
            {
                // In the left hand (a take with a tool in the right one leaves the thing there): CountCarried counts it, so
                // it must be equipped too (e209: build what=rawbrick-red «ran out of … none in my bag» with 4 in the hand).
                ItemSlot left = bot.LeftHandItemSlot;
                if (left == null || left.Empty || !match(left.Itemstack)) return false;
                ItemStack fromLeft = left.TakeOutWhole();
                if (!hand.Empty)
                {
                    ItemStack kept = PutInBag(hand.TakeOutWhole());
                    if (kept != null)
                    {
                        left.Itemstack = fromLeft;      // no room for what is in the right hand: leave things as they were
                        hand.Itemstack = kept;
                        SaveBag();
                        hand.MarkDirty();
                        left.MarkDirty();
                        return false;
                    }
                }
                hand.Itemstack = fromLeft;
                hand.MarkDirty();
                left.MarkDirty();
                SaveBag();
                SyncGear();
                return true;
            }
            ItemStack chosen = bag[i].TakeOutWhole();
            if (!hand.Empty)
            {
                ItemStack rest = PutInBag(hand.TakeOutWhole());
                if (rest != null)
                {
                    bag[i].Itemstack = chosen;          // no room for what is in the hand: leave things as they were
                    hand.Itemstack = rest;
                    SaveBag();
                    hand.MarkDirty();
                    return false;
                }
            }
            hand.Itemstack = chosen;
            hand.MarkDirty();
            SaveBag();
            SyncGear();
            return true;
        }

        /// <summary>Takes something from the bag into the left hand (tongs, a torch, a shield...).</summary>
        bool EquipLeft(System.Func<ItemStack, bool> match)
        {
            ItemSlot hand = bot.LeftHandItemSlot;
            if (!hand.Empty && match(hand.Itemstack)) return true;
            int i = BagFind(match);
            if (i < 0) return false;
            ItemStack chosen = bag[i].TakeOutWhole();
            if (!hand.Empty)
            {
                ItemStack rest = PutInBag(hand.TakeOutWhole());
                if (rest != null)
                {
                    bag[i].Itemstack = chosen;
                    hand.Itemstack = rest;
                    SaveBag();
                    return false;
                }
            }
            hand.Itemstack = chosen;
            hand.MarkDirty();
            SaveBag();
            SyncGear();
            return true;
        }

        void Unequip()
        {
            ItemSlot hand = bot.RightHandItemSlot;
            if (hand.Empty) return;
            ItemStack rest = PutInBag(hand.TakeOutWhole());
            hand.Itemstack = rest;
            hand.MarkDirty();
            SyncGear();
        }

        string CarriedText()
        {
            var sb = new StringBuilder();
            if (!bot.RightHandItemSlot.Empty) sb.Append("in hand ").Append(CodeOf(bot.RightHandItemSlot)).Append("; ");
            sb.Append("bag: ");
            bool any = false;
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty) continue;
                if (any) sb.Append(", ");
                sb.Append(CodeOf(bag[i])).Append(" x").Append(bag[i].StackSize);
                any = true;
            }
            if (!any) sb.Append("empty");
            return sb.ToString();
        }

        // ---- items on the ground ----

        List<EntityItem> GroundItems(Vec3d around, double r, System.Func<ItemStack, bool> match)
        {
            var list = new List<EntityItem>();
            Entity[] found = sapi.World.GetEntitiesAround(around, (float)r, (float)Math.Max(3, r / 2), e => e is EntityItem && e.Alive);
            foreach (Entity e in found)
            {
                var ei = (EntityItem)e;
                if (ei.Itemstack == null || !match(ei.Itemstack)) continue;
                Settle(ei);
                list.Add(ei);
            }
            list.Sort((a, b) => a.ServerPos.SquareDistanceTo(around).CompareTo(b.ServerPos.SquareDistanceTo(around)));
            return list;
        }

        /// <summary>
        /// With no player near, the server moves nothing: logs of a felled tree, stones from a wall stay hanging in the
        /// air where they broke loose. As physics would, let such a thing down onto whatever holds it below (water
        /// stops it at the surface). Things a player can see fall by themselves — unless they hang still all the same
        /// (20.10 lab: sticks over Никита in the air with the player watching as a spectator): a thing seen by a player is
        /// let down only when it does not fall.
        /// </summary>
        void Settle(EntityItem ei)
        {
            if (ei.OnGround) return;
            if (ei.IsTracked != 0 && Math.Abs(ei.ServerPos.Motion.Y) > 0.001) return;      // falling by itself
            IBlockAccessor ba = sapi.World.BlockAccessor;
            double y0 = ei.ServerPos.Y;
            int x = (int)Math.Floor(ei.ServerPos.X), z = (int)Math.Floor(ei.ServerPos.Z);
            var bp = new BlockPos(x, (int)Math.Floor(y0), z, 0);
            for (int i = 0; i < 64 && bp.Y > 0; i++, bp.Y--)
            {
                if (ba.GetBlock(bp, BlockLayersAccess.Fluid).Id != 0)
                {
                    if (i > 0) SetItemY(ei, bp.Y + 1);
                    return;
                }
                Cuboidf[] boxes = ba.GetBlock(bp).GetCollisionBoxes(ba, bp);
                if (boxes == null || boxes.Length == 0) continue;
                double top = bp.Y;
                foreach (Cuboidf c in boxes) top = Math.Max(top, bp.Y + c.Y2);
                if (top > y0 + 0.01) return;                  // inside something: leave it be
                if (y0 - top > 0.05) SetItemY(ei, top);
                return;
            }
        }

        /// <summary>Things hanging in the air round the bot let down (Settle), every look of its senses (Senses.cs).</summary>
        void SettleAround(Vec3d around, double r)
        {
            Entity[] found = sapi.World.GetEntitiesAround(around, (float)r, (float)r, e => e is EntityItem && e.Alive);
            foreach (Entity e in found) Settle((EntityItem)e);
        }

        static void SetItemY(EntityItem ei, double y)
        {
            ei.ServerPos.Y = y;
            ei.Pos.Y = y;
            ei.ServerPos.Motion.Set(0, 0, 0);
        }

        /// <summary>Walks to an item on the ground and takes it into the bag.</summary>
        IEnumerable<object> PickUp(EntityItem ei)
        {
            // No way to its very spot (a pit too low to stand in, under a floor, 18.10 Клод: «stuck on the way to … 1.38 m
            // left» over charcoal he had just dug): what lies within reach and in sight is reached for from where the
            // walk ended — what the bot could dig out from here it can take up from here.
            // Where the body does not fit (a pocket a block high in a seam just dug, 18.10 e289 Клод: «caught on the way»
            // over and over going for coal in a cell a block high — «рост его 2 блока, а идёт он к одному блоку»): not
            // walked into at all — taken from where the bot stands if it is in reach, else from the nearest spot round it
            // with room to stand from which it is in reach and in sight.
            Vec3d spot = ei.ServerPos.XYZ;
            if (!RoomToStand(new BlockPos((int)Math.Floor(spot.X), (int)Math.Floor(spot.Y + 0.01), (int)Math.Floor(spot.Z), 0)))
            {
                System.Func<Vec3d, bool> reaches = eye =>
                {
                    Vec3d at = ei.ServerPos.XYZ.AddCopy(0, 0.1, 0);
                    return eye.DistanceTo(at) <= Reach && ClearLine(eye, at, at.AsBlockPos);
                };
                if (!reaches(EyeAt(bot.ServerPos.XYZ)))
                {
                    foreach (object s in StandWhere(spot.AsBlockPos, reaches)) yield return s;
                }
                if (!ei.Alive) yield break;
                if (!reaches(EyeAt(bot.ServerPos.XYZ)))
                    throw new TaskFail(CodeOf(ei.Itemstack) + " at " + P(spot) + " lies where I do not fit (no room for my body there) and out of my reach");
            }
            else
            {
                IEnumerator<object> walk = WalkTo(ei.ServerPos.XYZ, 1.0).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        Vec3d eye = EyeAt(bot.ServerPos.XYZ), at = ei.ServerPos.XYZ.AddCopy(0, 0.1, 0);
                        if (!ei.Alive || eye.DistanceTo(at) > Reach || !ClearLine(eye, at, at.AsBlockPos)) throw;
                        break;
                    }
                    yield return walk.Current;
                }
            }
            if (!ei.Alive || ei.Itemstack == null) yield break;
            FaceTowards(ei.ServerPos.XYZ);
            ItemStack st = ei.Itemstack.Clone();
            int before = st.StackSize;
            ItemStack rest = PutInBag(st);
            int taken = before - (rest == null ? 0 : rest.StackSize);
            if (taken == 0) throw new TaskFail("my bag is full (" + CarriedText() + ")");
            ForestPicked(ei,CodeOf(st),taken);
            if (rest == null) ei.Die(EnumDespawnReason.PickedUp);
            else
            {
                ei.Itemstack = rest;
                ei.WatchedAttributes.MarkPathDirty("itemstack");
            }
            sapi.World.PlaySoundAt(CollectSound, bot, null, true, 16, 0.6f);
            yield return 0.25;
        }

        /// <summary>
        /// A needed thing lies at hand but the bag is full: as a player would, put one stack of something else down beside
        /// (bulk blocks first, never a tool or what is wanted) and take the needed one. 18.10 Клод: the bloomery base he had
        /// just crafted went on the ground (bag 16/16), and the build failed «I ran out of bloomerybase-north (none in my
        /// bag, on the ground…)» with it lying at his feet. False when there is nothing to put down.
        /// </summary>
        bool MakeRoom(System.Func<ItemStack, bool> wanted)
        {
            int best = -1, bestScore = 0;
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty) return true;
                ItemStack st = bag[i].Itemstack;
                if (wanted(st) || st.Collectible.Tool != null) continue;
                int score = (st.Block != null ? 1000000 : 0) + st.StackSize;
                if (score > bestScore) { best = i; bestScore = score; }
            }
            if (best < 0) return false;
            ItemStack drop = bag[best].TakeOutWhole();
            SaveBag();
            PutDown(drop, bot.ServerPos.XYZ, 120);
            Progress("my bag is full: put " + drop.StackSize + " " + CodeOf(drop) + " on the ground to make room");
            return true;
        }

        /// <summary>PickUp of a thing that is needed now: with a full bag, room is made for it first (MakeRoom).</summary>
        IEnumerable<object> PickUpNeeded(EntityItem ei, System.Func<ItemStack, bool> wanted)
        {
            bool full = false;
            IEnumerator<object> take = PickUp(ei).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!take.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    if (!f.Message.StartsWith("my bag is full")) throw;
                    full = true;
                    break;
                }
                yield return take.Current;
            }
            if (!full) yield break;
            if (!ei.Alive || !MakeRoom(wanted)) throw new TaskFail("my bag is full (" + CarriedText() + ")");
            foreach (object s in PickUp(ei)) yield return s;
        }

        IEnumerable<object> PickupSkill(string what, double r)
        {
            var match = Matcher(what);
            int got = 0;
            var names = new Dictionary<string, int>();
            // «Everything» is not what the bot just put down to make room: 20.10 Тимофей dropped his clay to take the meat
            // at his feet, and pickup took the clay back first — the bag full again, three times over. Named, it is taken.
            bool all = what == null || what == "all" || what == "";
            int mine = 0;
            // What stays lying, said by name (02.11 «Железный Брод»: Забава's harvest stopped at a full bag, onions and
            // carrots on the beds, and her pickup answered «nothing to pick up within 8 m» five times — the skipped and the
            // ones that did not fit went unsaid): kept off as junk for a tight bag; not fitting the full bag.
            var junk = new Dictionary<long, string>();
            var noFit = new Dictionary<long, ItemStack>();
            for (int guard = 0; guard < 64; guard++)
            {
                List<EntityItem> items = GroundItems(bot.ServerPos.XYZ, r, match);
                items.RemoveAll(e => noFit.ContainsKey(e.EntityId) && !FitsInBag(((EntityItem)e).Itemstack));
                if (all)
                {
                    int was = items.Count;
                    items.RemoveAll(e => LeftAlone(e));
                    mine = was - items.Count;
                    foreach (EntityItem e in items) if (SweepSkips(e.Itemstack)) junk[e.EntityId] = CodeOf(e.Itemstack) + " x" + e.Itemstack.StackSize;
                    items.RemoveAll(e => SweepSkips(e.Itemstack));        // flowers, spare seeds and earth: not into a tight bag
                }
                if (items.Count == 0) break;
                EntityItem ei = items[0];
                string code = CodeOf(ei.Itemstack);
                int n = ei.Itemstack.StackSize;
                if (!FitsInBag(ei.Itemstack))
                {
                    // The bag full and nothing of the kind to stack it on: not walked to; said at the end — the next ones
                    // may go onto stacks carried.
                    if (!all) throw new TaskFail("my bag is full (" + CarriedText() + ")");
                    noFit[ei.EntityId] = ei.Itemstack;
                    continue;
                }
                noFit.Remove(ei.EntityId);
                foreach (object s in PickUp(ei)) yield return s;
                got += n;
                int c;
                names.TryGetValue(code, out c);
                names[code] = c + n;
                Progress("picked up " + n + " " + code);
            }
            // Its own spears, arrows and stones standing in the ground or lying about (projectiles, not things on the ground),
            // and nobody's — as a player collects them (23.10 «Рудный Ключ»: Ратмир's pickup where he died took all but his
            // spear in the ground beside it).
            // (a throw goes 10–20 m: looked for as far as a player sees where it stuck)
            List<Entity> shots = LyingShots(bot.ServerPos.XYZ, Math.Max(r, 24), false);
            string shotsLeft = "";
            if (!all) shots.RemoveAll(e => !match((e as IProjectile).ProjectileStack));
            if (shots.Count > 0)
            {
                var tally = new ShotTally();
                foreach (object s in PickShots(shots, tally)) yield return s;
                foreach (Entity e in shots)
                {
                    if (e.Alive) continue;              // collected: the projectile is gone
                    string code = CodeOf((e as IProjectile).ProjectileStack) ?? e.Code.Path;
                    int c;
                    names.TryGetValue(code, out c);
                    names[code] = c + 1;
                    got++;
                }
                if (tally.NotPicked.Count > 0) shotsLeft = "; not taken: " + string.Join("; ", tally.NotPicked.ToArray());
            }
            // Nothing loose: what lies in piles on the ground (ground storage), as a player sees a thing laid down (25.10
            // «Железный Брод»: Забава's hoe mold in a pile — «nothing to pick up within 8 m»). Named — taken from the pile;
            // all — only said where (the village's piles of firewood are not everyone's to sweep up).
            string piles = "";
            if (got == 0)
            {
                IBlockAccessor ba = sapi.World.BlockAccessor;
                var seen = new List<string>();
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, (int)Math.Ceiling(r), 4, b => b is BlockGroundStorage, 32))
                {
                    var gs = ba.GetBlockEntity(p) as BlockEntityGroundStorage;
                    if (gs == null || gs is BlockEntityPitKiln || UseBlocked(p, talkPartner) != null) continue;
                    bool holds = false;
                    for (int i = 0; i < gs.Inventory.Count; i++)
                    {
                        ItemSlot sl = gs.Inventory[i];
                        if (sl == null || sl.Empty || !(all || match(sl.Itemstack))) continue;
                        holds = true;
                        if (all) seen.Add(CodeOf(sl) + " x" + sl.StackSize + " at " + P(p));
                    }
                    if (!holds || all) continue;
                    Dictionary<string, int> had = CarriedCounts();
                    foreach (object s in TakeFrom(p, match, 64, false)) yield return s;
                    var took = new Dictionary<string, int>();
                    CountNew(had, took);
                    foreach (var kv in took)
                    {
                        int c;
                        names.TryGetValue(kv.Key, out c);
                        names[kv.Key] = c + kv.Value;
                        got += kv.Value;
                    }
                }
                if (got == 0 && seen.Count > 0)
                    piles = "; in piles on the ground: " + string.Join(", ", seen.GetRange(0, Math.Min(6, seen.Count)).ToArray())
                        + " — take pos=x,y,z (all of it), or pickup what=<code>";
            }
            var full = new Dictionary<string, int>();
            foreach (var kv in noFit)
            {
                Entity e = sapi.World.GetEntityById(kv.Key);
                if (e == null || !e.Alive) continue;
                string code = CodeOf(kv.Value);
                int c;
                full.TryGetValue(code, out c);
                full[code] = c + kv.Value.StackSize;
            }
            string fullText = full.Count == 0 ? "" : "left lying, my bag is full (" + (bag.Count - FreeSlots()) + "/" + bag.Count + " places): "
                + Summary(full) + " — make room first (putaway or store what is not needed now), then pickup again";
            string junkText = junk.Count == 0 ? "" : "; left lying, not for a tight bag: " + string.Join(", ", new List<string>(junk.Values).ToArray())
                + " (pickup what=<code> takes it)";
            if (got == 0 && full.Count > 0)
                throw new TaskFail(fullText + junkText + " (" + CarriedText() + ")");
            // Loose flints and stones are blocks on the ground, not things (07.11 «Брод» №39): pointed at, when nothing was taken
            string looseText = "";
            if (got == 0)
            {
                foreach (BlockPos lp in FindBlocks(bot.ServerPos.XYZ, (int)Math.Max(4, Math.Min(16, r)), 3,
                    b => b.Code != null && b.Code.Path.StartsWith("loose", StringComparison.Ordinal), 1))
                {
                    looseText = "; " + sapi.World.BlockAccessor.GetBlock(lp).Code.Path + " lies at " + P(lp)
                        + " — a block on the ground, not a thing: take pos=" + lp.X + "," + lp.Y + "," + lp.Z + " (or dig) takes it up";
                    break;
                }
            }
            job.Status = (got == 0 ? "nothing to pick up within " + r + " m" + looseText : "picked up " + Summary(names) + "; " + CarriedText()) + shotsLeft
                + piles + (fullText.Length > 0 ? "; " + fullText : "") + junkText
                + (mine > 0 ? " (left what I put down myself; pickup what=… takes it back)" : "");
        }

        /// <summary>Whether the bag takes at least one of the stack: an empty place, or a stack of the same with room.</summary>
        bool FitsInBag(ItemStack st)
        {
            if (st == null || bag == null) return false;
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty) return true;
                if (bag[i].Itemstack.Collectible == st.Collectible && bag[i].Itemstack.StackSize < bag[i].Itemstack.Collectible.MaxStackSize) return true;
            }
            return false;
        }

        static string Summary(Dictionary<string, int> counts)
        {
            var sb = new StringBuilder();
            foreach (var kv in counts)
            {
                if (sb.Length > 0) sb.Append(", ");
                sb.Append(kv.Key).Append(" x").Append(kv.Value);
            }
            return sb.ToString();
        }

        // ---- giving and dropping ----

        // Items the bot threw or dropped on purpose: no bot picks them up for a while (entity id -> until),
        // except the bot they were thrown to (entity id -> that bot).
        readonly Dictionary<long, double> noCollect = new Dictionary<long, double>();
        const double GiveWatchSec = 6;          // a thing thrown to a player: watched this long for them to pick it up
        readonly Dictionary<long, ClaudeBotSystem> giftTo = new Dictionary<long, ClaudeBotSystem>();

        /// <summary>
        /// Puts a thing down at someone's feet (or the bot's own): it lands there and stays, nothing flies off down a slope
        /// or away up a look. A player picks it up by walking on it, as a thing a friend dropped for them.
        /// </summary>
        const double TossFar = 6, TossUp = 6, TossDown = 5;     // how far a thing is tossed to someone (give)

        /// <summary>
        /// Someone a thing can be tossed to from here: a few metres off, up or down a little, and seen plainly — no full
        /// block between the eyes and their body (e65).
        /// </summary>
        bool TossReach(Entity who)
        {
            if (who == null || bot == null) return false;
            Vec3d me = bot.ServerPos.XYZ, them = who.ServerPos.XYZ;
            double dy = them.Y - me.Y;
            if (HorizDist(me, them) > TossFar || dy > TossUp || dy < -TossDown) return false;
            Vec3d body = them.AddCopy(0, 1.0, 0);
            return ClearLine(EyeAt(me), body, body.AsBlockPos);
        }

        Entity PutDown(ItemStack st, Vec3d feet, double leaveAloneSec, ClaudeBotSystem forBot = null)
        {
            Entity e = sapi.World.SpawnItemEntity(st, feet.AddCopy(0, 0.25, 0), new Vec3d(0, 0.02, 0));
            if (e != null)
            {
                e.WatchedAttributes.SetString("byPlayerUid", "claudebot");
                noCollect[e.EntityId] = Seconds + leaveAloneSec;
                if (forBot != null) giftTo[e.EntityId] = forBot;
            }
            sapi.World.PlaySoundAt(ThrowSound, bot, null, true, 16, 0.3f);
            return e;
        }

        /// <summary>
        /// Another bot hands this one a thing, bag to bag as two people pass it from hand to hand; what does not fit (a
        /// full bag) comes back. Told as a gift, as a thing picked up from that bot is.
        /// </summary>
        internal ItemStack Receive(ItemStack st, string fromName)
        {
            if (bot == null || !bot.Alive) return st;
            string code = CodeOf(st);
            int n = st.StackSize;
            int before = CountCarried(s => s != null && CodeOf(s) == code);
            ItemStack rest = PutInBag(st);
            int got = n - (rest == null ? 0 : rest.StackSize);
            if (got > 0)
            {
                SyncGear();
                Emit(Ev("bot", "msg", "got " + got + " " + code + " from " + fromName + SpoiledOnLanding(code, got, before) + "; " + CarriedText()));
            }
            return rest;
        }

        /// <summary>
        /// 10.11 e501: Твердислав handed Олесе 3 raw meat; she saw «got 3 redmeat-raw» and no meat in the bag — the stack had
        /// spoiled in the giver's bag and turned into rot the moment it lay in hers (the game updates a stack's spoilage when
        /// it is touched). Said in the event, so the receiver does not hunt for a thing that was never fresh.
        /// </summary>
        string SpoiledOnLanding(string code, int got, int before)
        {
            if (code == null || code == "rot") return "";
            int lost = got - (CountCarried(s => s != null && CodeOf(s) == code) - before);
            return lost > 0 ? " (" + lost + " of them were spoiled already: turned to rot as they landed)" : "";
        }

        /// <summary>
        /// The spoilage of what is carried brought up to date, as the game does it for a player's inventory when the stacks
        /// are touched: food gone fully rotten becomes rot now, before it is picked, given or counted as food (e501).
        /// </summary>
        void FreshenBag()
        {
            try
            {
                var slots = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
                for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
                foreach (ItemSlot s in slots)
                    if (s != null && !s.Empty) s.Itemstack.Collectible.UpdateAndGetTransitionStates(sapi.World, s);
                SaveBag();
                SyncGear();
            }
            catch (Exception) { }
        }

        Entity Throw(ItemStack st, Vec3d towards, double leaveAloneSec, ClaudeBotSystem forBot = null)
        {
            Vec3d from = bot.ServerPos.XYZ.Add(0, bot.LocalEyePos.Y - 0.3, 0);
            Vec3d dir = towards.SubCopy(from);
            double len = Math.Max(0.01, dir.Length());
            Vec3d vel = new Vec3d(dir.X / len * 0.18, 0.12, dir.Z / len * 0.18);
            Entity e = sapi.World.SpawnItemEntity(st, from.Add(dir.X / len * 0.4, 0, dir.Z / len * 0.4), vel);
            if (e != null)
            {
                e.WatchedAttributes.SetString("byPlayerUid", "claudebot");     // nobody can take it for a second, as with a player's throw
                noCollect[e.EntityId] = Seconds + leaveAloneSec;
                if (forBot != null) giftTo[e.EntityId] = forBot;
            }
            sapi.World.PlaySoundAt(ThrowSound, bot, null, true, 16, 0.5f);
            return e;
        }

        bool LeftAlone(Entity e)
        {
            double until;
            if (!noCollect.TryGetValue(e.EntityId, out until)) return false;
            if (Seconds < until) return true;
            noCollect.Remove(e.EntityId);
            giftTo.Remove(e.EntityId);
            return false;
        }

        /// <summary>Whether this bot threw the item to that bot (a gift it picks up, though others leave it alone).</summary>
        bool GaveTo(Entity item, ClaudeBotSystem to)
        {
            ClaudeBotSystem b;
            return giftTo.TryGetValue(item.EntityId, out b) && b == to && LeftAlone(item);
        }

        /// <summary>Takes up to n of what out of hands and bag.</summary>
        ItemStack TakeOut(System.Func<ItemStack, bool> match, int n)
        {
            ItemStack got = null;
            var slots = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            foreach (ItemSlot s in slots)
            {
                if (n <= 0) break;
                if (s.Empty || !match(s.Itemstack)) continue;
                if (got != null && !got.Equals(sapi.World, s.Itemstack, GlobalConstants.IgnoredStackAttributes)) continue;
                // One stack no bigger than the game allows: a player's slot holds no more, so a bigger toss would
                // land as an impossible stack in their inventory. Callers take out again for the rest.
                int room = got == null ? s.Itemstack.Collectible.MaxStackSize : got.Collectible.MaxStackSize - got.StackSize;
                if (room <= 0) break;
                ItemStack part = s.TakeOut(Math.Min(Math.Min(n, s.StackSize), room));
                s.MarkDirty();
                if (got == null) got = part;
                else got.StackSize += part.StackSize;
                n -= part.StackSize;
            }
            SaveBag();
            SyncGear();
            return got;
        }

        /// <summary>
        /// What give hands over, as a list (the admin's wish, 10.10: «передавать вещи не по одному, а списком»):
        /// items=[["what", n], ...] or ["what:n", ...], list="what:n,what:n", or what= n= for one thing; n "all" — all of
        /// it the bot carries, no n — one.
        /// </summary>
        static List<KeyValuePair<string, int>> GiveList(JObject o)
        {
            var list = new List<KeyValuePair<string, int>>();
            var items = o["items"] as JArray;
            if (items == null && o["list"] != null)
            {
                items = new JArray();
                foreach (string part in ((string)o["list"]).Split(',')) if (part.Trim().Length > 0) items.Add(part.Trim());
            }
            if (items == null)
            {
                list.Add(new KeyValuePair<string, int>(What(o, null), (int?)o["n"] ?? 1));
                return list;
            }
            foreach (JToken t in items)
            {
                string what, count = null;
                if (t is JArray pair && pair.Count > 0)
                {
                    what = (string)pair[0];
                    if (pair.Count > 1) count = (string)pair[1];
                }
                else
                {
                    what = ((string)t ?? "").Trim();
                    int colon = what.LastIndexOf(':');
                    string tail = colon > 0 ? what.Substring(colon + 1).Trim() : null;
                    int dummy;
                    if (tail != null && (tail == "all" || int.TryParse(tail, out dummy)))
                    {
                        count = tail;
                        what = what.Substring(0, colon).Trim();
                    }
                }
                if (string.IsNullOrEmpty(what)) continue;
                int n;
                if (count == "all") n = int.MaxValue;
                else if (count == null || !int.TryParse(count, out n) || n < 1) n = 1;
                list.Add(new KeyValuePair<string, int>(what, n));
            }
            if (list.Count == 0) throw new TaskFail("give what? items=[[\"what\",n],...] or list=what:n,what:n");
            return list;
        }

        const double GiveChaseSec = 120;        // the first stretch of a give's chase after a recipient on the move; gaining on them adds more
        const double GiveChaseMax = 300;        // …but never more than this
        const double GiveWalkFar = 200;         // m: a recipient farther than this is walked to in legs first, not by one give

        IEnumerable<object> GiveSkill(string player, List<KeyValuePair<string, int>> list, JObject heat = null)
        {
            // A bag on its back is given as a player gives one: taken off first, its places emptied as unwear does
            // (22.10 e458: Клод wore three linen sacks and «give linensack» said «I have no linensack»).
            var offs = new List<string>();
            foreach (var kv in list)
            {
                var named = Matcher(kv.Key);
                int lack = kv.Value - CountCarried(st => named(st) && HeatRequirement(st, heat));
                for (int k = 0; k < lack; k++)
                {
                    int slot = -1;
                    ItemSlot[] h = BagHolders();
                    for (int i = 0; i < h.Length; i++)
                        if (h[i] != null && !h[i].Empty && named(h[i].Itemstack)
                            && (slot < 0 || BagSlotsOf(h[i].Itemstack) < BagSlotsOf(h[slot].Itemstack))) slot = i;
                    if (slot < 0) break;
                    offs.Add(CodeOf(h[slot]));
                    foreach (object s in UnwearSkill(new JObject { ["slot"] = slot })) yield return s;
                }
            }
            string tookOff = offs.Count > 0 ? "; took off my back first: " + string.Join(", ", offs.ToArray()) : "";
            // What the bot has none of is said in the end; with none of anything there is nothing to go for.
            var have = new List<KeyValuePair<string, int>>();
            var none = new List<string>();
            foreach (var kv in list)
            {
                var named = Matcher(kv.Key);
                if (CountCarried(st => named(st) && HeatRequirement(st, heat)) > 0) have.Add(kv);
                else none.Add(kv.Key.TrimStart('='));
            }
            if (have.Count == 0) throw new TaskFail("I have no " + string.Join(", ", none.ToArray()) + " (" + CarriedText() + ")");
            string lacking = (none.Count > 0 ? "; I have no " + string.Join(", ", none.ToArray()) : "") + tookOff;
            // A player or another bot: a bot picks up what is thrown to it, other bots leave it alone.
            Entity who = Someone(player);
            if (who == null) throw new TaskFail("no such player or bot in the world: " + player);
            ClaudeBotSystem toBot = BotOf(who);
            player = NameOf(who);
            // Catch up wherever they go (a toss reaches only a step or two): every few seconds the bot
            // aims again at where they are now, as one follows someone to hand them something.
            // A chase that closes the gap goes on (26.11 «Тест-100» e1: «keeps walking away (85 m)», 272 times in a night — the
            // fixed two minutes ran out at 85 m while the giver was gaining): every 8 m gained is 45 s more, up to GiveChaseMax.
            double until = Seconds + GiveChaseSec, hardUntil = Seconds + GiveChaseMax;
            double bestGap = who.ServerPos.DistanceTo(bot.ServerPos.XYZ);
            // Too far to walk to in one go: «no path» three times over 475 m (60 + 54 times that night) — go to their side first
            // (ctl.py sends the walk in legs before a give to one farther than 120 m), then give.
            double startGap = HorizDist(bot.ServerPos.XYZ, who.ServerPos.XYZ);
            if (startGap > GiveWalkFar)
                throw new TaskFail(player + " is " + N(startGap) + " m away: too far to walk to with it in one go; go to them first (go " + player
                    + "), then give", "no_path");
            // What is carried for them is no step on the way (Steps.cs IsStepItem).
            var gifts = new List<System.Func<ItemStack, bool>>();
            foreach (var kv in have) gifts.Add(Matcher(kv.Key));
            cargo = st =>
            {
                foreach (var g in gifts) if (g(st)) return true;
                return false;
            };
            bool downHollow = false, tossed = false;
            try
            {
                // Walks that get no closer to them while they stand about: no way to them, said so after the third, not
                // chased for two minutes (19.10 e389: Чеслава in a grove over a drop, «no way over the land» dozens of
                // times a second for 120 s, then «Богумила keeps walking away» — she stood by the fire).
                int fruitless = 0;
                string lastFail = null;
                while (who.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 2.5 && Seconds < until)
                {
                    double before = who.ServerPos.DistanceTo(bot.ServerPos.XYZ), walkFrom = Seconds;
                    Vec3d theyWere = who.ServerPos.XYZ.Clone();
                    string failed = null;
                    // «Погоди, несу!»: a neighbour on a walk of its own stands for the giver near it (Receiving.cs, e8).
                    if (toBot != null)
                    {
                        handoverTarget = toBot;
                        toBot.HandoverComing(this, 8);
                    }
                    IEnumerator<object> walk = WalkTo(who.ServerPos.XYZ, 1.8, 4).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            failed = f.Message;
                            break;
                        }
                        yield return walk.Current;
                    }
                    who = Someone(player);
                    if (who == null) throw new TaskFail(player + " is gone");
                    // Down in a hollow with no way out (Pits.cs IntoHollow): to its rim over them, and thrown down from there,
                    // as a player throws a friend in a sinkhole what he needs (26.10 Железный Брод: Забава, sent to give Ратмир a
                    // few things in the sinkhole, walked down after him and was shut in too).
                    if (failed != null && hollowRefusedAt >= walkFrom && hollowRim != null)
                    {
                        if (HorizDist(bot.ServerPos.XYZ, who.ServerPos.XYZ) > HollowThrow)
                        {
                            IEnumerator<object> rim = WalkTo(Center(hollowRim), 1.5).GetEnumerator();
                            while (true)
                            {
                                try { if (!rim.MoveNext()) break; }
                                catch (TaskFail) { break; }
                                yield return rim.Current;
                            }
                        }
                        if (HorizDist(bot.ServerPos.XYZ, who.ServerPos.XYZ) <= HollowThrow)
                        {
                            downHollow = true;
                            break;
                        }
                    }
                    double after = who.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                    if (after < bestGap - 8)
                    {
                        bestGap = after;
                        until = Math.Min(hardUntil, Math.Max(until, Seconds + 45));
                    }
                    if (after > before - 0.5 && who.ServerPos.XYZ.DistanceTo(theyWere) < 3)
                    {
                        if (failed != null) lastFail = failed;
                        // Close and in plain sight with no way up or down to them (on a chimney, in a pit they dug): handed
                        // over from here — at arm's length as it is, else tossed to them, as a player tosses a friend a thing
                        // (13.11 «Проба» e65: the elder on a cobble stack 5 m up, then in a hole 3 under, 3 m off — Лука's two
                        // axes «между нами стена или яма», though a throw reached).
                        if (fruitless >= 1 && who.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= 3.5) break;
                        if (fruitless >= 1 && toBot == null && TossReach(who))
                        {
                            tossed = true;
                            break;
                        }
                        if (++fruitless >= 3)
                            throw new TaskFail("no path to " + player + " (" + N(after) + " m away, standing about): "
                                + (lastFail ?? "the walk got no closer"));
                        yield return 1.0;          // a moment before trying again, not every tick
                    }
                    else fruitless = 0;
                }
            }
            finally
            {
                cargo = null;
                if (toBot != null)
                {
                    toBot.HandoverComing(this, 0);
                    if (handoverTarget == toBot) handoverTarget = null;
                }
            }
            if (!downHollow && !tossed && who.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 3.5)
                throw new TaskFail(player + " keeps walking away (" + N(who.ServerPos.DistanceTo(bot.ServerPos.XYZ)) + " m): not caught up; follow them (follow "
                    + player + ") and hand it over when they stop, or try again later");
            string downWords = downHollow ? " (thrown down to them into the hollow from " + P(BodyFeet()) + ")"
                : tossed ? " (tossed to them from " + P(BodyFeet()) + ", " + N(who.ServerPos.DistanceTo(bot.ServerPos.XYZ)) + " m: no way on foot to where they stand)" : "";
            // Spoiled in the bag since the last look (e501): rot now, not handed over as the food it was.
            FreshenBag();
            // Gone from the bag on the way (eaten, put down, spent): said so, not «their bag is full».
            have.RemoveAll(kv => CountCarried(st => Matcher(kv.Key)(st) && HeatRequirement(st, heat)) == 0);
            if (have.Count == 0)
                throw new TaskFail("I have no " + string.Join(", ", list.ConvertAll(kv => kv.Key.TrimStart('=')).ToArray())
                    + " any more (" + CarriedText() + ")");
            Vec3d at = who.ServerPos.XYZ.Add(0, 0.8, 0);
            Attend(who, 10);
            FaceTowards(at);
            yield return 0.3;
            var parts = new List<string>();         // "4 clay-blue" for each thing handed over
            // By the codes really handed over, not the word asked for (13.11 «Проба» e37: what=cattailroot matched the
            // vegetable-cookedcattailroot first in the bag; «gave PlayerA 8 cattailroot» while the raw 8 stayed).
            var realCodes = new List<string>();
            var realCounts = new Dictionary<string, int>();
            System.Action<ItemStack, int> count = (st, k) =>
            {
                if (st == null || k <= 0) return;
                string c = CodeOf(st) ?? "?";
                if (c.StartsWith("game:", StringComparison.Ordinal)) c = c.Substring(5);
                if (!realCounts.ContainsKey(c)) { realCounts[c] = 0; realCodes.Add(c); }
                realCounts[c] += k;
            };
            System.Func<string> realText = () => string.Join(", ", realCodes.ConvertAll(c => realCounts[c] + " " + c).ToArray());
            if (toBot != null)
            {
                // Bot to bot: from bag to bag, hand to hand; what its full bag does not take stays with the giver (14.10 e85:
                // put at its feet, a rope was never found again — «подбор ничего не взял»), only what the giver's own bag
                // no longer takes either goes down at the other's feet.
                PlayAnim("interactstatic");
                int down = 0, kept = 0;
                foreach (var kv in have)
                {
                    var named = Matcher(kv.Key);
                    System.Func<ItemStack, bool> match = st => named(st) && HeatRequirement(st, heat);
                    int n = kv.Value, given = 0, handed = 0;
                    while (given < n)
                    {
                        ItemStack st = TakeOut(match, n - given);
                        if (st == null) break;
                        int size = st.StackSize;
                        given += size;
                        ItemStack kind = st.Clone();
                        ItemStack rest = toBot.Receive(st, botName);     // the bag takes it out of st as it fills
                        handed += size - (rest == null ? 0 : rest.StackSize);
                        count(kind, size - (rest == null ? 0 : rest.StackSize));
                        if (rest != null && rest.StackSize > 0)
                        {
                            int back = rest.StackSize;
                            rest = PutInBag(rest);
                            kept += back - (rest == null ? 0 : rest.StackSize);
                            if (rest != null && rest.StackSize > 0)
                            {
                                down += rest.StackSize;
                                PutDown(rest, who.ServerPos.XYZ, 60, toBot);
                            }
                            break;                                          // its bag is full: the rest of this thing stays
                        }
                        yield return 0.3;
                    }
                    if (handed > 0) parts.Add(handed + " " + kv.Key.TrimStart('='));
                }
                StopAnim("interactstatic");
                SyncGear();
                if (parts.Count == 0 && down == 0)
                    throw new TaskFail(player + "'s bag is full: nothing handed over, it all stays with me (" + CarriedText() + ")");
                job.Status = "gave " + player + " " + (realCodes.Count > 0 ? realText() : string.Join(", ", parts.ToArray()))
                    + (kept > 0 ? "; " + kept + " more stay with me: " + player + "'s bag is full" : "")
                    + (down > 0 ? "; " + down + " more at their feet (both bags full)" : "") + downWords + lacking;
                yield break;
            }
            var thrown = new List<Entity>();
            foreach (var kv in have)
            {
                var named = Matcher(kv.Key);
                System.Func<ItemStack, bool> match = st => named(st) && HeatRequirement(st, heat);
                int n = kv.Value, given = 0;
                while (given < n)
                {
                    ItemStack st = TakeOut(match, n - given);
                    if (st == null) break;
                    given += st.StackSize;
                    count(st, st.StackSize);
                    Entity e = PutDown(st, who.ServerPos.XYZ, 60, toBot);       // at the player's feet, as a friend drops a thing
                    if (e != null) thrown.Add(e);
                    yield return 0.3;
                }
                if (given > 0) parts.Add(given + " " + kv.Key.TrimStart('='));
            }
            // Given means picked up: what still lies on the ground after a while was not taken. The game lets nobody take a
            // thrown thing for its first second, and a player walks up to it: looked at every half second up to 6 s (11.11
            // the player: «они не успели заметить, что вещь оказалась на земле, потому что я её мгновенно подобрал» — at 1,5 s
            // the shovel and the vessel were «not picked up», and the bot went to take them back and found nothing).
            int lying = 0;
            Vec3d where = null;
            for (double waited = 0; waited < GiveWatchSec; waited += 0.5)
            {
                yield return 0.5;
                lying = 0;
                foreach (Entity e in thrown)
                {
                    var ei = e as EntityItem;
                    if (ei == null || !ei.Alive || ei.Itemstack == null) continue;
                    lying += ei.Itemstack.StackSize;
                    where = ei.ServerPos.XYZ;
                }
                if (lying == 0 && waited >= 1.0) break;
            }
            // Not taken: the bot picks its things up again rather than leaving them on the ground (12.11 «Проба» e23:
            // Василиса's 4 cattail roots lay at the store — «отдача не прошла», then «у меня их нет», then «там их нет»).
            int tookBack = 0;
            if (lying > 0)
            {
                foreach (Entity e in thrown)
                {
                    var ei = e as EntityItem;
                    if (ei == null || !ei.Alive || ei.Itemstack == null) continue;
                    int sz = ei.Itemstack.StackSize;
                    IEnumerator<object> pick = PickUp(ei).GetEnumerator();
                    bool ok = true;
                    while (true)
                    {
                        try
                        {
                            if (!pick.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            ok = false;
                            break;
                        }
                        yield return pick.Current;
                    }
                    if (ok && !ei.Alive) tookBack += sz;
                }
            }
            string what = realCodes.Count > 0 ? realText() : string.Join(", ", parts.ToArray());
            job.Status = (lying == 0 ? "gave " + player + " " + what
                : tookBack >= lying ? "offered " + what + " to " + player + ", but they did not take it (" + GiveWatchSec
                                  + " s; their bag may be full, or they are busy) — I picked it all up again, it is in my bag"
                : "threw " + what + " to " + player + ", but " + (lying - tookBack) + " still lie on the ground at " + P(where)
                  + " (not picked up" + (tookBack > 0 ? "; " + tookBack + " I took back" : "") + ")") + downWords + lacking;
        }

        /// <summary>A stack's traits (a bush cutting carries its bush's), in brackets; empty when it has none.</summary>
        static string TraitsText(ItemStack st)
        {
            string t = st == null || st.Attributes == null ? null : st.Attributes.GetString("traits", null);
            return string.IsNullOrEmpty(t) ? "" : " (" + t.Replace(",", " ") + ")";
        }

        static bool HasTrait(ItemStack st, string trait)
        {
            string t = st == null || st.Attributes == null ? null : st.Attributes.GetString("traits", null);
            if (string.IsNullOrEmpty(t)) return trait == "none";
            foreach (string one in t.Split(',')) if (string.Equals(one.Trim(), trait, StringComparison.OrdinalIgnoreCase)) return true;
            return false;
        }

        /// <summary>
        /// drop what= [n=1] [slot=N] [trait=…]: down at its feet. slot= — that place of the bag only (bag and status tell each
        /// place's number), trait= — only stacks with that trait (a bush cutting's: weakrooted…; none — with no traits):
        /// cuttings of one kind with other traits told apart (21.10 20:43 e430: Клод could not, and dropped both blackberry
        /// cuttings, the good one too).
        /// </summary>
        IEnumerable<object> DropSkill(string what, int n, int? slot = null, string trait = null)
        {
            System.Func<ItemStack, bool> named = what == null ? (st => true) : Matcher(what);
            System.Func<ItemStack, bool> match = st => named(st) && (trait == null || HasTrait(st, trait));
            string wanted = (what ?? "") + (trait != null ? " with " + trait : "");
            // At its feet, half a step ahead: not tossed where it looks (up a slope it flew far).
            System.Func<Vec3d> front = () => bot.ServerPos.XYZ.Add(Math.Sin(bot.ServerPos.Yaw) * 0.5, 0, Math.Cos(bot.ServerPos.Yaw) * 0.5);
            if (slot != null)
            {
                int k = slot.Value;
                if (k < 0 || k >= bag.Count || bag[k].Empty) throw new TaskFail("place " + k + " of my bag is empty (" + CarriedText() + ")");
                ItemStack there = bag[k].Itemstack;
                if (!match(there)) throw new TaskFail("place " + k + " of my bag holds " + CodeOf(there) + TraitsText(there) + ", not " + wanted);
                ItemStack part = bag[k].TakeOut(Math.Min(n, there.StackSize));
                bag[k].MarkDirty();
                SaveBag();
                SyncGear();
                PutDown(part, front(), 600);
                job.Status = "dropped " + part.StackSize + " " + CodeOf(part) + TraitsText(part) + " from place " + k + " of my bag";
                yield break;
            }
            int dropped = 0;
            var what1 = new List<string>();
            while (dropped < n)
            {
                ItemStack st = TakeOut(match, n - dropped);
                if (st == null) break;
                dropped += st.StackSize;
                what1.Add(st.StackSize + " " + CodeOf(st) + TraitsText(st));
                PutDown(st, front(), 600);
                yield return 0.3;
            }
            if (dropped == 0) throw new TaskFail("I have no " + wanted + " (" + CarriedText() + ")");
            job.Status = "dropped " + string.Join(", ", what1.ToArray());
        }

        // ---- containers ----

        /// <summary>Chests, crates, barrels... nearest first; with tools also tool racks and tools leaning on walls (Storage.cs).</summary>
        List<BlockPos> Containers(Vec3d around, int r, int vr, bool tools = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // Only blocks that can be containers: a house full of chiseled blocks and beams (all with block
            // entities) would otherwise fill the nearest-64 list before any chest.
            List<BlockPos> withEntity = FindBlocks(around, r, vr, b => b.EntityClass != null && (b is BlockContainer
                || b.EntityClass.Contains("Container") || b.EntityClass.Contains("Crate") || b.EntityClass.Contains("Barrel")
                || b.EntityClass.Contains("Vessel") || b.EntityClass.Contains("Basket")
                || (tools && (b is BlockGroundStorage || b is BlockToolRack))), 64);
            var list = new List<BlockPos>();
            foreach (BlockPos p in withEntity)
            {
                BlockEntity be = ba.GetBlockEntity(p);
                IInventory inv = InventoryAt(be);
                if (inv == null || inv.Count == 0) continue;
                if (be is BlockEntityGroundStorage && !LeaningSpot(be)) continue;     // piles on the floor are not chests
                if (OnWall(be) && UseBlocked(p, talkPartner) != null) continue;
                // Buried — every side under a full block: a ruin's chest in the ground is no store a player knows of or can
                // open (16.11 «Проба» e175: Марфа's `store vegetable-carrot` was sent to a chest-east under the muddy gravel
                // by the water, 48701 107 60679 — «no place to stand where I see the chest», twice).
                if (!Exposed(p)) continue;
                list.Add(p);
            }
            return list;
        }

        /// <summary>Opens or closes a chest's lid for everyone watching, with the chest's own sound.</summary>
        void Lid(BlockPos pos, bool open)
        {
            // Its own look inside (StoreLooks.cs): what changed since its last look; the contents it leaves, remembered.
            if (open) StoreLookOpen(pos);
            else StoreLookClose(pos);
            var oc = sapi.World.BlockAccessor.GetBlockEntity(pos) as BlockEntityOpenableContainer;
            if (oc != null) sapi.World.PlaySoundAt(open ? oc.OpenSound : oc.CloseSound, pos, 0, null);
            if (sapi.World.BlockAccessor.GetBlockEntity(pos) is BlockEntityGenericTypedContainer)
            {
                var pk = new OpenContainerLidPacket { EntityId = bot.EntityId, Opened = open };
                sapi.Network.BroadcastBlockEntityPacket(pos, 5001, SerializerUtil.Serialize(pk));
            }
        }

        /// <summary>Goes to a container and takes up to n of what into the bag (the first match into the hand if equip).</summary>
        /// <summary>
        /// Gets a block within arm's reach the way a player does: up close if there is a way, otherwise the
        /// reach from where the bot ends up will do (crates stacked in a corner, a chest behind a table).
        /// </summary>
        IEnumerable<object> ReachFor(BlockPos pos)
        {
            var c = new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5);
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(c) <= 3.5) yield break;
            string fail = null;
            IEnumerator<object> walk = WalkTo(new Vec3d(pos.X + 0.5, pos.Y, pos.Z + 0.5), 2.0).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!walk.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    fail = f.Message;
                    break;
                }
                yield return walk.Current;
            }
            if (fail != null && EyeAt(bot.ServerPos.XYZ).DistanceTo(c) > Reach) throw new TaskFail(fail);
        }

        IEnumerable<object> TakeFrom(BlockPos pos, System.Func<ItemStack, bool> match, int n, bool equip)
        {
            foreach (object s in ReachToUse(pos)) yield return s;       // seen and within reach, as a player opens it
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(pos);
            IInventory inv = InventoryAt(be);
            if (inv == null) throw new TaskFail("the container at " + P(pos) + " is gone");
            if (OnWall(be))
            {
                string blocked = UseBlocked(pos, talkPartner);
                if (blocked != null) throw new TaskFail(blocked);
            }
            FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5));
            Lid(pos, true);
            yield return 0.6;
            int taken = 0;
            bool capacityBlocked = false;
            for (int i = 0; i < inv.Count && taken < n; i++)
            {
                ItemSlot s = inv[i];
                if (s == null || s.Empty || !match(s.Itemstack)) continue;
                ItemStack part = s.TakeOut(Math.Min(n - taken, s.StackSize));
                s.MarkDirty();
                taken += part.StackSize;
                if (equip && bot.RightHandItemSlot.Empty)
                {
                    bot.RightHandItemSlot.Itemstack = part;
                    bot.RightHandItemSlot.MarkDirty();
                    SyncGear();
                    continue;
                }
                ItemStack rest = PutInBag(part);
                if (rest != null && CompactBag() > 0) rest = PutInBag(rest);     // a full bag of part stacks: laid together first
                if (rest != null)
                {
                    capacityBlocked = true;
                    // TakeOut can leave a larger remainder in this source slot.
                    // Return only the rejected part; never overwrite what stayed.
                    if (s.Empty) s.Itemstack = rest;
                    else s.Itemstack.StackSize += rest.StackSize;
                    s.MarkDirty();
                    taken -= rest.StackSize;
                    break;
                }
                yield return 0.15;
            }
            be.MarkDirty(true);
            if (taken > 0) TookFromWall(be);
            CensusTouched(pos);     // also a take that found nothing: the census row that sent the bot here is stale (e243, the saw in a jug)
            yield return 0.3;
            Lid(pos, false);
            if (taken == 0) throw new TaskFail(capacityBlocked
                ? "my bag is full; nothing taken from " + P(pos)
                : "no matching items in the container at " + P(pos));
            if (equip) Equip(match);
        }

        /// <summary>
        /// The places a put takes from: the bag, and with hands the hands too (what=named: as a player puts what he holds,
        /// 25.10 e488 Горазд: «store soil» — «nothing like that in my bag (in hand soil-low-none…)» an hour long, 90 soil kept).
        /// </summary>
        List<ItemSlot> PutSources(bool hands)
        {
            var from = new List<ItemSlot>();
            for (int i = 0; i < bag.Count; i++) from.Add(bag[i]);
            if (hands)
            {
                from.Add(bot.RightHandItemSlot);
                from.Add(bot.LeftHandItemSlot);
            }
            return from;
        }

        /// <summary>The first carried thing of the kind (the bag first; the hands too with hands), or null.</summary>
        ItemStack FirstCarried(System.Func<ItemStack, bool> match, bool hands)
        {
            foreach (ItemSlot sl in PutSources(hands)) if (sl != null && !sl.Empty && match(sl.Itemstack)) return sl.Itemstack;
            return null;
        }

        /// <summary>The stores' census looks at this store again on its next tick (Census.cs Touched).</summary>
        void CensusTouched(BlockPos pos)
        {
            try
            {
                sapi.ModLoader.GetModSystem<StoreCensus>()?.Touched(pos);
            }
            catch (Exception) { }
        }

        /// <summary>Puts what (or everything but the tool in hand) into a container; hands: what is held goes in too.</summary>
        IEnumerable<object> PutInto(BlockPos pos, System.Func<ItemStack, bool> match, int n, bool hands = false)
        {
            foreach (object s in ReachToUse(pos)) yield return s;
            BlockEntity found = sapi.World.BlockAccessor.GetBlockEntity(pos);
            if (OnWall(found)) throw new TaskFail("tools on the wall at " + P(pos) + " are not a chest: stash leans tools on walls, hang puts them on racks");
            var be = found as BlockEntityContainer;
            if (be == null) throw new TaskFail("the container at " + P(pos) + " is gone");
            FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5));
            Lid(pos, true);
            yield return 0.6;
            int put = 0;
            IInventory inv = be.Inventory;
            // A crate keeps one kind of thing (as the game lets players fill it): what is in it, or the first put in.
            CollectibleObject crateKind = null;
            bool crate = be is BlockEntityCrate;
            if (crate) for (int k = 0; k < inv.Count && crateKind == null; k++) if (!inv[k].Empty) crateKind = inv[k].Itemstack.Collectible;
            List<ItemSlot> from = PutSources(hands);
            bool fromHand = false;
            for (int i = 0; i < from.Count && put < n; i++)
            {
                ItemSlot src = from[i];
                if (src == null || src.Empty || !match(src.Itemstack)) continue;
                if (crate && crateKind != null && src.Itemstack.Collectible != crateKind) continue;
                if (crate && crateKind == null) crateKind = src.Itemstack.Collectible;
                int before = put;
                // Onto the stacks of the same first (a direct merge, as a player drags: food of other freshness too),
                // only then into empty places (14.10 the cellar's vessels: «full» of part stacks of turnips).
                for (int k = 0; k < inv.Count && !src.Empty && put < n; k++)
                {
                    if (inv[k].Empty || inv[k].Itemstack.Collectible != src.Itemstack.Collectible) continue;
                    int moved = MergeOnto(src, inv[k], Math.Min(n - put, src.StackSize));
                    if (moved > 0) put += moved;
                }
                for (int k = 0; k < inv.Count && !src.Empty && put < n; k++)
                {
                    if (!inv[k].Empty) continue;
                    int moved = src.TryPutInto(sapi.World, inv[k], Math.Min(n - put, src.StackSize));
                    if (moved > 0) { put += moved; inv[k].MarkDirty(); }
                }
                if (i >= bag.Count && put > before)
                {
                    src.MarkDirty();
                    fromHand = true;
                }
                yield return 0.15;
            }
            if (fromHand) SyncGear();
            CompactBag();
            SaveBag();
            be.MarkDirty(true);
            if (put > 0) CensusTouched(pos);
            yield return 0.3;
            Lid(pos, false);
            if (put == 0) throw new TaskFail(NothingPutWhy(pos, inv, match, crate, hands));
            job.Status = "put " + put + " items into the container at " + P(pos) + "; " + CarriedText();
        }

        /// <summary>
        /// Why a put moved nothing, one cause each (17.10 Михаил: «no matching items in my bag, or the container is full» five times
        /// in 25 minutes at a chest full 36 of 36 — the agent read it as a wrong name and stored again): nothing of the kind in the bag;
        /// a crate of another kind; or the container full, with how full and a store nearby that has room.
        /// </summary>
        string NothingPutWhy(BlockPos pos, IInventory inv, System.Func<ItemStack, bool> match, bool crate, bool hands = false)
        {
            ItemStack sample = FirstCarried(match, hands);
            if (sample == null) return "nothing put: nothing like that in my bag" + (hands ? " or hands" : "") + " (" + CarriedText() + ")";
            int used = 0;
            CollectibleObject holds = null;
            for (int k = 0; k < inv.Count; k++) if (!inv[k].Empty) { used++; if (holds == null) holds = inv[k].Itemstack.Collectible; }
            // «container is full» stays in the words: excavation.py and errands.py set the store aside by it.
            string why = crate && holds != null && holds != sample.Collectible
                ? "nothing put: the container is full for " + CodeOf(sample) + " — a crate keeps one kind and the one at " + P(pos) + " holds " + holds.Code.ToShortString()
                : "nothing put: the container is full — " + used + "/" + inv.Count + " places taken at " + P(pos) + ", no room for " + CodeOf(sample);
            BlockPos alt = null;
            try { alt = StoreTarget(st => st.Collectible == sample.Collectible, hands); }
            catch (TaskFail) { }
            if (alt != null && alt.Equals(pos)) alt = null;
            return why + (alt != null
                ? "; a store with room nearby: " + sapi.World.BlockAccessor.GetBlock(alt).Code.ToShortString() + " at " + P(alt) + " (store pos=" + P(alt) + ")"
                : "; no other store with room within 16 m: compact this one, or set up a new chest");
        }

        /// <summary>
        /// What of one slot goes onto another, as a player drags a stack onto a stack: a direct merge (food of other
        /// freshness goes on too — the game averages it; its automatic merge keeps such stacks apart). The quantity moved.
        /// </summary>
        int MergeOnto(ItemSlot from, ItemSlot to, int quantity)
        {
            if (from == null || to == null || from.Empty || quantity <= 0) return 0;
            Unspill(from.Itemstack);
            if (!to.Empty) Unspill(to.Itemstack);
            int before = from.StackSize;
            var op = new ItemStackMoveOperation(sapi.World, EnumMouseButton.Left, (EnumModifierKey)0, EnumMergePriority.DirectMerge, quantity);
            from.TryPutInto(to, ref op);
            int moved = before - (from.Empty ? 0 : from.StackSize);
            if (moved > 0) { from.MarkDirty(); to.MarkDirty(); }
            return moved;
        }

        /// <summary>
        /// An empty liquid container that still carries «contents» of nothing (a bowl or bucket emptied down to 0 L keeps
        /// the record): the record dropped, as the game does when it empties one itself (BlockContainer.SetContents). Such
        /// a bowl never stacks with a clean one (BlockLiquidContainerBase.TryMergeStacks: one with content, one without).
        /// </summary>
        void Unspill(ItemStack st)
        {
            if (st == null || st.Attributes == null || !st.Attributes.HasAttribute("contents")) return;
            if (st.Collectible is BlockLiquidContainerBase lc)
            {
                ItemStack c = lc.GetContent(st);
                if (c == null || c.StackSize <= 0) st.Attributes.RemoveAttribute("contents");
            }
            else if (st.Attributes["contents"] is Vintagestory.API.Datastructures.ITreeAttribute t && t.Count == 0) st.Attributes.RemoveAttribute("contents");
        }

        string compactMiss;         // the last pair of one kind that would not lie together, and how they differ

        /// <summary>Part stacks of one kind laid together in a set of places; how many places came free.</summary>
        int CompactSlots(List<ItemSlot> slots)
        {
            int freed = 0;
            for (int j = slots.Count - 1; j > 0; j--)
            {
                ItemSlot from = slots[j];
                if (from == null || from.Empty) continue;
                for (int i = 0; i < j && !from.Empty; i++)
                {
                    ItemSlot to = slots[i];
                    if (to == null || to.Empty || to.Itemstack.Collectible != from.Itemstack.Collectible) continue;
                    if (to.StackSize >= to.Itemstack.Collectible.MaxStackSize) continue;
                    if (MergeOnto(from, to, from.StackSize) == 0)
                    {
                        string a = from.Itemstack.Attributes == null ? "{}" : from.Itemstack.Attributes.ToJsonToken();
                        string b = to.Itemstack.Attributes == null ? "{}" : to.Itemstack.Attributes.ToJsonToken();
                        compactMiss = CodeOf(from.Itemstack) + " " + from.StackSize + " onto " + to.StackSize + ": "
                            + (a.Length > 160 ? a.Substring(0, 160) : a) + " vs " + (b.Length > 160 ? b.Substring(0, 160) : b);
                    }
                }
                if (from.Empty) freed++;
            }
            return freed;
        }

        /// <summary>The bag's part stacks laid together (after every put and take); how many places came free.</summary>
        int CompactBag()
        {
            if (bag == null) return 0;
            var slots = new List<ItemSlot>();
            for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            int freed = CompactSlots(slots);
            if (freed > 0) SaveBag();
            return freed;
        }

        /// <summary>
        /// compact [pos=x,y,z]: the bag's part stacks of one kind laid together, and those of the container pos= names (the
        /// bot goes to it, opens it, as a player sorts a chest). 14.10: «у них много предметов, которые лежат по
        /// разным слотам, но их можно сложить в один слот».
        /// </summary>
        IEnumerable<object> CompactSkill(JObject o)
        {
            compactMiss = null;
            int bagFreed = CompactBag();
            if (o["pos"] == null && o["x"] == null)
            {
                job.Status = "compact: " + (bagFreed > 0 ? bagFreed + " places freed in my bag" : "my bag has no part stacks to lay together")
                    + (compactMiss != null ? "; would not lie together: " + compactMiss : "") + "; " + CarriedText();
                yield break;
            }
            BlockPos pos = ContainerArg(o, null);
            if (Locked(pos)) throw new TaskFail("the container at " + P(pos) + " is locked");
            foreach (object s in ReachToUse(pos)) yield return s;
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(pos);
            if (OnWall(be)) throw new TaskFail("tools on the wall at " + P(pos) + " are not a chest");
            IInventory inv = InventoryAt(be);
            if (inv == null) throw new TaskFail("the container at " + P(pos) + " is gone");
            FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5));
            Lid(pos, true);
            yield return 0.6;
            var slots = new List<ItemSlot>();
            for (int i = 0; i < inv.Count; i++) slots.Add(inv[i]);
            int freed = CompactSlots(slots);
            int free = 0;
            for (int i = 0; i < inv.Count; i++) if (inv[i].Empty) free++;
            be.MarkDirty(true);
            yield return 0.3;
            Lid(pos, false);
            job.Status = "compact: " + freed + " places freed in the container at " + P(pos) + " (free " + free + " of " + inv.Count + ")"
                + (bagFreed > 0 ? "; " + bagFreed + " in my bag" : "") + (compactMiss != null ? "; would not lie together: " + compactMiss : "");
        }

        /// <summary>
        /// The tail of a «missing» failure the plan reads (workplan_runtime / planfetch.py): the codes of everything the matcher
        /// accepts and how many the bag should hold in all — « {need==code|=code n=9 [min=1]}» (min: how many are enough to go on). The village's stores are known to the
        /// Python census only, so the mod says WHAT is missing and the plan fetches it from any store, as a player walks to
        /// his storehouse when the chest by the forge has none. "" when the matcher accepts too many things (a free choice).
        /// </summary>
        string NeedTag(System.Func<ItemStack, bool> match, int n, int min = 0)
        {
            var sb = new StringBuilder();
            int count = 0;
            foreach (Item it in sapi.World.Items)
            {
                if (it?.Code == null) continue;
                bool ok = false;
                try { ok = match(new ItemStack(it)); } catch (Exception) { }
                if (!ok) continue;
                if (++count > 24) return "";
                sb.Append(count > 1 ? "|=" : "=").Append(it.Code.ToShortString());
            }
            foreach (Block bl in sapi.World.Blocks)
            {
                if (bl?.Code == null || bl.Id == 0) continue;
                bool ok = false;
                try { ok = match(new ItemStack(bl)); } catch (Exception) { }
                if (!ok) continue;
                if (++count > 24) return "";
                sb.Append(count > 1 ? "|=" : "=").Append(bl.Code.ToShortString());
            }
            return count == 0 ? "" : " {need=" + sb + " n=" + Math.Max(1, n) + (min > 0 && min < n ? " min=" + min : "") + "}";
        }

        BlockPos NearestContainerWith(Vec3d around, int r, System.Func<ItemStack, bool> match)
        {
            foreach (BlockPos p in Containers(around, r, 8, true))          // a floor above or below too
            {
                IInventory inv = InventoryAt(sapi.World.BlockAccessor.GetBlockEntity(p));
                if (inv == null || InCharcoalPit(sapi.World, p)) continue;              // a charcoal pit's wood is no store (Charcoal.cs)
                for (int i = 0; i < inv.Count; i++)
                {
                    if (inv[i] != null && !inv[i].Empty && match(inv[i].Itemstack)) return p;
                }
            }
            return null;
        }

        /// <summary>
        /// Gets a tool or item into the right hand the way a player would look for it: own bag first,
        /// then lying around, then the chests nearby. Fails with what was searched, so Claude can ask for it.
        /// </summary>
        IEnumerable<object> Fetch(string what, int r = 16) => FetchTo(what, false, r);

        IEnumerable<object> FetchTo(string what, bool left, int r)
        {
            var match = Matcher(what);
            System.Func<bool> equip = () => left ? EquipLeft(match) : Equip(match);
            if (equip()) yield break;
            List<EntityItem> lying = GroundItems(bot.ServerPos.XYZ, r, match);
            if (lying.Count > 0)
            {
                Progress("going to pick up " + CodeOf(lying[0].Itemstack) + " lying at " + P(lying[0].ServerPos.XYZ));
                foreach (object s in PickUpNeeded(lying[0], match)) yield return s;
                if (equip()) yield break;
            }
            BlockPos chest = NearestContainerWith(bot.ServerPos.XYZ, Math.Min(r, 16), match);
            if (chest != null)
            {
                Progress("taking " + what + " from the container at " + P(chest));
                foreach (object s in TakeFrom(chest, match, 1, !left)) yield return s;
                if (equip()) yield break;
            }
            throw new TaskFail("need " + what + ": not in my bag, not on the ground within " + r + " m, not in containers nearby" + WornNote(what) + NeedTag(match, 1));
        }
    }
}
