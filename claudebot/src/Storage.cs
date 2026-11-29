using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Tools on walls. Leaning against a wall, as a player does with shift + right click: the game's ground storage
    /// with the wall-halves layout, two tools per spot, the same steps as BlockGroundStorage.CreateStorage and
    /// BlockEntityGroundStorage.putOrGetItemSingle, which need a player. Hanging on a tool rack (four hooks), as
    /// BlockEntityToolrack.PutInSlot. Fetch and take find tools on walls like in chests (Items.cs), and a wall spot
    /// left empty goes away as in the game.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        Block groundStorage;

        Block GroundStorageBlock => groundStorage ?? (groundStorage = sapi.World.GetBlock(new AssetLocation("game:groundstorage")));

        static GroundStorageProperties WallProps(ItemStack st)
        {
            if (st == null) return null;
            CollectibleBehaviorGroundStorable bh = st.Collectible.GetBehavior<CollectibleBehaviorGroundStorable>();
            GroundStorageProperties p = bh == null ? null : bh.StorageProps;
            return p != null && p.Layout == EnumGroundStorageLayout.WallHalves ? p : null;
        }

        /// <summary>Tools by a wall, not a pile of planks or a pot standing on the floor.</summary>
        static bool LeaningSpot(BlockEntity be)
        {
            var gs = be as BlockEntityGroundStorage;
            return gs != null && gs.StorageProps != null && gs.StorageProps.Layout == EnumGroundStorageLayout.WallHalves
                && gs.Inventory != null && gs.Inventory.Count > 1;
        }

        /// <summary>The wall an empty cell on firm ground can take a tool against, checked as the game checks it; null if none.</summary>
        BlockFacing WallBeside(BlockPos cell, GroundStorageProperties props)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block gs = GroundStorageBlock;
            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
            if (at.Id != 0 && !at.IsReplacableBy(gs)) return null;
            if (ba.GetBlock(cell, BlockLayersAccess.Fluid).Id != 0) return null;
            BlockPos below = cell.DownCopy();
            if (!ba.GetBlock(below).CanAttachBlockAt(ba, gs, below, BlockFacing.UP)) return null;
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                BlockPos w = cell.AddCopy(f).Up(props.WallOffY - 1);
                if (ba.GetBlock(w).CanAttachBlockAt(ba, gs, w, f.Opposite)) return f;
            }
            return null;
        }

        /// <summary>Someone stands in this cell (a player, the bot, another bot or a creature): a tool put there would push them up.</summary>
        bool Occupied(BlockPos cell)
        {
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (p.Entity != null && InCell(p.Entity.ServerPos.XYZ, cell)) return true;
            }
            if (InCell(bot.ServerPos.XYZ, cell)) return true;
            // Another bot stands there too (12.10: a road's cell dug out from under a neighbour's feet). Not an animal: a
            // hen on a cellar's lid kept it shut for good; animals step away (AnyoneIn still keeps blocks out of them).
            foreach (Entity e in sapi.World.GetEntitiesAround(new Vec3d(cell.X + 0.5, cell.Y + 0.5, cell.Z + 0.5), 1.5f, 2.5f, x => x is EntityPlayerBot && x.Alive && x != bot))
            {
                if (InCell(e.ServerPos.XYZ, cell)) return true;
            }
            return false;
        }

        static bool InCell(Vec3d v, BlockPos cell) =>
            (int)Math.Floor(v.X) == cell.X && (int)Math.Floor(v.Z) == cell.Z && Math.Abs((int)Math.Floor(v.Y) - cell.Y) <= 1;

        /// <summary>Where to lean the next tool: a spot by a wall with one tool and room for another, else the nearest free wall.</summary>
        BlockPos NearestWallSpot(Vec3d near, int r, GroundStorageProperties props, string forPlayer, HashSet<long> skip)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos best = null;
            double bestD = double.MaxValue;
            int cx = (int)Math.Floor(near.X), cy = (int)Math.Floor(near.Y), cz = (int)Math.Floor(near.Z);
            for (int dx = -r; dx <= r; dx++)
            {
                for (int dz = -r; dz <= r; dz++)
                {
                    for (int dy = -2; dy <= 2; dy++)
                    {
                        double d = Sq(dx) + Sq(dz) + Sq(dy) * 2;
                        var cell = new BlockPos(cx + dx, cy + dy, cz + dz, 0);
                        BlockEntity be = ba.GetBlockEntity(cell);
                        if (be != null)
                        {
                            if (!LeaningSpot(be)) continue;
                            var gs = (BlockEntityGroundStorage)be;
                            if (!gs.Inventory[0].Empty && !gs.Inventory[1].Empty) continue;
                            d -= 1000;
                        }
                        else if (d >= bestD || WallBeside(cell, props) == null || Occupied(cell)) continue;
                        if (d >= bestD || skip.Contains(Key(cell)) || WorkBlocked(cell, forPlayer) != null) continue;
                        bestD = d;
                        best = cell;
                    }
                }
            }
            return best;
        }

        /// <summary>
        /// Leans tools against walls near a point (or where the bot stands): every tool a player can lean, or what=axe.
        /// Spots with one tool get a second one first, then the nearest free walls.
        /// </summary>
        IEnumerable<object> StashSkill(JObject o)
        {
            string what = What(o, "tools");
            System.Func<ItemStack, bool> named = what == "tools" ? (st => true) : Matcher(what);
            System.Func<ItemStack, bool> match = st => named(st) && WallProps(st) != null;
            Vec3d near = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int r = Math.Min(12, (int?)o["r"] ?? 6);
            string forPlayer = ForPlayer(o);
            if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) Unequip();   // a torch in the left hand stays
            if (BagFind(match) < 0)
                throw new TaskFail("I have no " + (what == "tools" ? "tools" : what) + " that lean on walls (" + CarriedText() + ")");
            var placed = new List<string>();
            var skip = new HashSet<long>();
            for (int guard = 0; guard < 32 && BagFind(match) >= 0; guard++)
            {
                GroundStorageProperties props = WallProps(bag[BagFind(match)].Itemstack);
                BlockPos spot = NearestWallSpot(near, r, props, forPlayer, skip);
                if (spot == null)
                {
                    if (placed.Count == 0) throw new TaskFail("no free place by a wall within " + r + " m of " + P(near));
                    Progress("no more free places by the walls");
                    break;
                }
                string fail = null;
                IEnumerator<object> walk = ReachFor(spot).GetEnumerator();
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
                if (fail == null)
                {
                    FaceTowards(new Vec3d(spot.X + 0.5, spot.Y + 0.3, spot.Z + 0.5));
                    PlayAnim("interactstatic");
                    yield return 0.4;
                    StopAnim("interactstatic");
                    string code;
                    fail = LeanOne(spot, match, out code);
                    if (fail == null)
                    {
                        placed.Add(code);
                        yield return 0.3;
                        continue;
                    }
                }
                skip.Add(Key(spot));
                Progress("not at " + P(spot) + ": " + fail);
            }
            if (placed.Count == 0) throw new TaskFail("could not lean anything against a wall");
            job.Status = "leaned against the wall: " + string.Join(", ", placed.ToArray()) + "; " + CarriedText();
        }

        /// <summary>Leans one matching tool from the bag at a spot. Null when done, else why not.</summary>
        string LeanOne(BlockPos spot, System.Func<ItemStack, bool> match, out string code)
        {
            code = null;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int bi = BagFind(match);
            if (bi < 0) return "nothing left to lean";
            BlockEntity found = ba.GetBlockEntity(spot);
            var be = found as BlockEntityGroundStorage;
            if (found == null)
            {
                BlockFacing wall = WallBeside(spot, WallProps(bag[bi].Itemstack));
                if (wall == null || Occupied(spot)) return "the place is taken";
                ba.SetBlock(GroundStorageBlock.BlockId, spot);
                be = ba.GetBlockEntity(spot) as BlockEntityGroundStorage;
                if (be == null) return "could not put anything down there";
                be.MeshAngle = (float)Math.Atan2(wall.Normali.X, wall.Normali.Z);
                be.AttachFace = wall;
            }
            else if (!LeaningSpot(found)) return "something else stands there";
            be.DetermineStorageProperties(bag[bi]);
            ItemSlot slot = be.Inventory[0].Empty ? be.Inventory[0] : be.Inventory[1];
            code = CodeOf(bag[bi]);
            if (!slot.Empty || bag[bi].TryPutInto(sapi.World, slot, 1) <= 0)
            {
                if (be.Inventory.Empty) ba.SetBlock(0, spot);
                return "no room for " + code;
            }
            slot.MarkDirty();
            bag[bi].MarkDirty();
            SaveBag();
            be.DetermineStorageProperties(null);        // collision and selection boxes of what stands there now
            be.MarkDirty(true);
            WallSound(be);
            return null;
        }

        void WallSound(BlockEntityGroundStorage be)
        {
            if (be.StorageProps == null || be.StorageProps.PlaceRemoveSound == null) return;
            sapi.World.PlaySoundAt(be.StorageProps.PlaceRemoveSound, be.Pos.X + 0.5, be.Pos.Y, be.Pos.Z + 0.5, null,
                0.88f + (float)sapi.World.Rand.NextDouble() * 0.24f, 16f);
        }

        // ---- tool racks on walls ----

        static readonly AssetLocation RackSound = new AssetLocation("game:sounds/player/buildhigh");

        /// <summary>What a tool rack takes: tools and things marked rackable, as BlockEntityToolrack.PutInSlot checks.</summary>
        static bool Rackable(ItemStack st)
        {
            if (st == null) return false;
            if (st.Collectible.GetTool(new DummySlot(st)).HasValue) return true;
            JsonObject a = st.Collectible.Attributes;
            return a != null && a["rackable"].AsBool();
        }

        /// <summary>What a block keeps things in: a chest's inventory, tools by a wall, a tool rack; null if none.</summary>
        static IInventory InventoryAt(BlockEntity be)
        {
            var rack = be as BlockEntityToolrack;
            if (rack != null) return rack.inventory;
            var c = be as BlockEntityContainer;
            return c == null ? null : c.Inventory;
        }

        static bool OnWall(BlockEntity be) => be is BlockEntityToolrack || be is BlockEntityGroundStorage;

        /// <summary>
        /// Why the bot must not take from or hang on a rack or a wall spot for that player, or null: a claim without
        /// the right to use things, a lock on the rack, a reinforced spot by the wall (the game lets nobody pick it up).
        /// </summary>
        string UseBlocked(BlockPos pos, string forPlayer)
        {
            IPlayer p = PlayerByName(forPlayer);
            LandClaim[] claims = sapi.World.Claims.Get(pos);
            if (claims != null && claims.Length > 0)
            {
                if (p == null) return P(pos) + " is in " + claims[0].LastKnownOwnerName + "'s claim (say for whom I work: for=PlayerName)";
                if (sapi.World.Claims.TestAccess(p, pos, EnumBlockAccessFlags.Use) != EnumWorldAccessResponse.Granted)
                {
                    return p.PlayerName + " may not use things at " + P(pos) + " (" + claims[0].LastKnownOwnerName + "'s claim)";
                }
            }
            ModSystemBlockReinforcement rein = sapi.ModLoader.GetModSystem<ModSystemBlockReinforcement>();
            if (rein == null) return null;
            if (sapi.World.BlockAccessor.GetBlockEntity(pos) is BlockEntityGroundStorage && rein.IsReinforced(pos)) return "the tools at " + P(pos) + " are reinforced";
            BlockReinforcement r = rein.GetReinforcment(pos);
            bool locked = p != null ? rein.IsLockedForInteract(pos, p) : r != null && r.Locked;
            return locked ? "the rack at " + P(pos) + " is locked" : null;
        }

        /// <summary>After taking from a rack or a spot by the wall: the game's sound, and a wall spot left empty goes away.</summary>
        void TookFromWall(BlockEntity be)
        {
            if (be is BlockEntityToolrack)
            {
                sapi.World.PlaySoundAt(RackSound, be.Pos, 0, null, false);
                return;
            }
            var gs = be as BlockEntityGroundStorage;
            if (gs == null) return;
            WallSound(gs);
            BlockPos pos = gs.Pos.Copy();
            if (!gs.Inventory.Empty)
            {
                gs.DetermineStorageProperties(null);
                return;
            }
            sapi.World.BlockAccessor.SetBlock(0, pos);
            sapi.World.BlockAccessor.TriggerNeighbourBlockUpdate(pos);
        }

        /// <summary>The nearest tool rack with a free hook that the bot may use.</summary>
        BlockPos NearestFreeRack(Vec3d near, int r, string forPlayer, HashSet<long> skip)
        {
            foreach (BlockPos p in FindBlocks(near, r, 4, b => b is BlockToolRack, 64))
            {
                var be = sapi.World.BlockAccessor.GetBlockEntity(p) as BlockEntityToolrack;
                if (be == null || skip.Contains(Key(p)) || UseBlocked(p, forPlayer) != null) continue;
                for (int i = 0; i < be.inventory.Count; i++)
                {
                    if (be.inventory[i].Empty) return p;
                }
            }
            return null;
        }

        /// <summary>Hangs tools on the tool racks near a point (or the bot): every tool a rack takes, or what=axe.</summary>
        IEnumerable<object> HangSkill(JObject o)
        {
            string what = What(o, "tools");
            System.Func<ItemStack, bool> named = what == "tools" ? (st => true) : Matcher(what);
            System.Func<ItemStack, bool> match = st => named(st) && Rackable(st);
            Vec3d near = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int r = Math.Min(24, (int?)o["r"] ?? 12);
            string forPlayer = ForPlayer(o);
            if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) Unequip();   // a torch in the left hand stays
            // Tongs are held in the left hand at the anvil (SmithSkill): asked for by name, they come off it into the bag to
            // hang (24.11 «Проба» e292: «I have no tongs for a tool rack» with the tongs in the hand, and the resident
            // told the player «стойка деревянные клещи не берёт» — the game's rack takes them).
            ItemSlot leftHand = bot.LeftHandItemSlot;
            if (what != "tools" && BagFind(match) < 0 && !leftHand.Empty && match(leftHand.Itemstack))
            {
                ItemStack rest = PutInBag(leftHand.TakeOutWhole());
                if (rest != null) { leftHand.Itemstack = rest; leftHand.MarkDirty(); throw new TaskFail("my bag is full: no room to take the " + CodeOf(rest) + " off my left hand to hang it"); }
                leftHand.MarkDirty();
                SaveBag();
                SyncGear();
            }
            if (BagFind(match) < 0)
            {
                // Carried but not for a rack: the game's rule said (BlockEntityToolrack: a tool, or an item marked rackable).
                int other = BagFind(named);
                ItemStack shown = other >= 0 ? bag[other].Itemstack : !leftHand.Empty && named(leftHand.Itemstack) ? leftHand.Itemstack : null;
                if (what != "tools" && shown != null)
                    throw new TaskFail("the tool rack does not take " + CodeOf(shown) + ": the game's rack holds only tools and things made to hang on it "
                        + "(rackable); lean it against a wall (stash) or put it in a chest");
                throw new TaskFail("I have no " + (what == "tools" ? "tools" : what) + " for a tool rack in my bag or hands (" + CarriedText() + ")");
            }
            var hung = new List<string>();
            var skip = new HashSet<long>();
            for (int guard = 0; guard < 32 && BagFind(match) >= 0; guard++)
            {
                BlockPos rack = NearestFreeRack(near, r, forPlayer, skip);
                if (rack == null)
                {
                    if (hung.Count == 0) throw new TaskFail("no tool rack with a free hook within " + r + " m of " + P(near));
                    Progress("no more free hooks on the racks");
                    break;
                }
                string fail = null;
                IEnumerator<object> walk = ReachFor(rack).GetEnumerator();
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
                if (fail == null)
                {
                    FaceTowards(new Vec3d(rack.X + 0.5, rack.Y + 0.5, rack.Z + 0.5));
                    PlayAnim("interactstatic");
                    yield return 0.4;
                    StopAnim("interactstatic");
                    string code;
                    fail = HangOne(rack, match, out code);
                    if (fail == null)
                    {
                        hung.Add(code);
                        yield return 0.3;
                        continue;
                    }
                }
                skip.Add(Key(rack));
                Progress("not on the rack at " + P(rack) + ": " + fail);
            }
            if (hung.Count == 0) throw new TaskFail("could not hang anything on a rack");
            job.Status = "hung on the racks: " + string.Join(", ", hung.ToArray()) + "; " + CarriedText();
        }

        /// <summary>Hangs one matching tool from the bag on a free hook of a rack. Null when done, else why not.</summary>
        string HangOne(BlockPos pos, System.Func<ItemStack, bool> match, out string code)
        {
            code = null;
            var be = sapi.World.BlockAccessor.GetBlockEntity(pos) as BlockEntityToolrack;
            if (be == null) return "the rack is gone";
            int bi = BagFind(match);
            if (bi < 0) return "nothing left to hang";
            for (int i = 0; i < be.inventory.Count; i++)
            {
                if (!be.inventory[i].Empty) continue;
                code = CodeOf(bag[bi]);
                if (bag[bi].TryPutInto(sapi.World, be.inventory[i], 1) <= 0) return "the rack does not take " + code;
                bag[bi].MarkDirty();
                SaveBag();
                be.inventory[i].MarkDirty();
                be.MarkDirty(true);
                sapi.World.PlaySoundAt(RackSound, pos, 0, null, false);
                return null;
            }
            return "the rack is full";
        }
    }
}
