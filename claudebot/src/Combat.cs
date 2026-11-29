using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        readonly CollisionTester combatTerrain = new CollisionTester();
        bool combatBackstepping;
        Vec3d combatStepWaypoint;
        static readonly Cuboidf CombatFoot = new Cuboidf(-0.09f, 0, -0.09f, 0.09f, 0.2f, 0.09f);

        static bool IsAdultWolf(Entity creature) =>
            creature.Code?.Path.StartsWith("wolf-", StringComparison.Ordinal) == true &&
            creature.Code.Path.Contains("-adult-");

        /// <summary>
        /// attack entity=&lt;id&gt;: the mind names a creature it sees, the body fights it to the end (Defense.cs FightSteps — the
        /// same loop as self-defence and a hunt of game that fights back). Since 21.11 (decision of the server's admin,
        /// docs/permadeath-survival-audit.md §8.6) a player in survival mode and the village's own kept animals may be named
        /// too; never another resident (a bot) nor the game's traders and villagers.
        /// </summary>
        IEnumerable<object> AttackSkill(JObject order)
        {
            long id;
            if (!long.TryParse((string)order["entity"] ?? (string)order["animal"] ?? (string)order["id"], out id) || id <= 0)
                throw new TaskFail("attack needs entity=<id> (the number from state sight or animals)");
            Entity target = sapi.World.GetEntityById(id);
            if (target == null || !target.Alive) throw new TaskFail("attack: #" + id + " is not here alive");
            string why = AttackWhyNot(target);
            if (why != null) throw new TaskFail("attack: #" + id + " " + why);
            bool player = target is EntityPlayer;
            if (!target.IsInteractable || target.ServerPos.Dimension != bot.ServerPos.Dimension ||
                target.ServerPos.DistanceTo(bot.ServerPos.XYZ) > HelpRange + 8)
                throw new TaskFail("attack: #" + id + " " + target.Code.Path + " is " + (int)target.ServerPos.DistanceTo(bot.ServerPos.XYZ) + " m off, beyond " + (HelpRange + 8));
            if (bot.MountedOn != null) throw new TaskFail("attack: I am mounted");
            if (fight != null) throw new TaskFail("attack: I am already fighting " + fight.FoeCode, "busy");
            string blocked = player ? null : WorkBlocked(target.ServerPos.AsBlockPos, ForPlayer(order));     // (someone's claim keeps its animals)
            if (blocked != null) throw new TaskFail(blocked);
            int rays = 0;
            if (!EntitySeen(EyeAt(bot.ServerPos.XYZ), target, ref rays))
                throw new TaskFail("attack: #" + id + " " + target.Code.Path + " is out of sight");
            string weapon = ((string)order["with"])?.Trim().ToLowerInvariant();
            if (weapon == "") weapon = null;
            string lacking = ChosenWeaponWhyNot(weapon, player);
            if (lacking != null) throw new TaskFail("attack: " + lacking);
            Fight ordered = StartFight(target, null, ordered: true, weapon: weapon);
            foreach (object step in AwaitFight(ordered)) yield return step;
            if (ordered.Unsafe != null && ordered.Result != "killed")
                // Not safe to go on (CombatSafety.cs): said so, with what became of the body getting away.
                throw new TaskFail("attack #" + id + " " + ordered.FoeCode + ": could not fight it safely — " + ordered.Unsafe + "; "
                    + (ordered.Result == "retreated" ? "got away (" + Math.Round(HealthNow(), 1) + " hp left)"
                        : ordered.Result == "died" ? "it killed me getting away"
                        : ordered.Result == "long" ? "could not get away, it is still after me (" + Math.Round(HealthNow(), 1) + " hp left)"
                        : ordered.Result ?? "interrupted"),
                    ordered.Result == "died" ? "hurt" : "hazard");
            if (ordered.Result != "killed")
                throw new TaskFail("attack #" + id + " " + ordered.FoeCode + ": " + (ordered.Result ?? "interrupted"), ordered.Result == "died" ? "hurt" : null);
            Progress("killed " + ordered.FoeCode + " #" + id + " (" + ordered.Hits + " blows landed, took " + Math.Round(Math.Max(0, ordered.HpStart - HealthNow()), 1) + ")");
        }

        /// <summary>
        /// The job waits while the body fights the fight it began (an order, a hunt): the game's mind of the creature kept
        /// thinking with no player near (Rope.cs), and the fight ended if the job is stopped or disposed.
        /// </summary>
        IEnumerable<object> AwaitFight(Fight ordered)
        {
            Entity target = ordered.Foe;
            EnumEntityState previousState = target.State;
            long movement = target is EntityPlayer ? -1 : KeepLedMoving(target);       // (a player's body moves by itself)
            try
            {
                while (fight == ordered) yield return null;
            }
            finally
            {
                if (movement >= 0) sapi.Event.UnregisterGameTickListener(movement);
                if (target.Alive && target.IsTracked == 0 && previousState != EnumEntityState.Active)
                    target.State = previousState;
                if (fight == ordered)
                {
                    ordered.Result = ordered.Body.Alive ? "stopped" : "died";
                    EndFight(pickShots: false);
                }
                finishFightOrder = false;       // consumed, or nobody left to consume it (the job stopped)
            }
        }

        /// <summary>Why the order may not fight this one, or null: alive and a creature, an animal (kept ones too) or a player
        /// in survival mode — never another resident, nor a trader or a villager of the game (a drifter is a humanoid of
        /// the game too: only "humanoid-…" are left out).</summary>
        string AttackWhyNot(Entity e)
        {
            string code = e.Code?.Path ?? "?";
            if (e is EntityPlayerBot) return "(" + (e.GetName() ?? code) + ") is a resident: residents do not fight residents";
            if (e is EntityTradingHumanoid || code.StartsWith("humanoid", StringComparison.Ordinal)) return "(" + code + ") is a trader or villager: never";
            if (e is EntityPlayer) return SurvivalPlayer(e) ? null : "(" + PlayerNameOf(e) + ") is a player in creative or spectator mode: he cannot be hurt";
            if (!(e is EntityAgent) || !e.Alive) return "(" + code + ") is no creature to fight";
            return null;
        }

        /// <summary>A fight the body chose (an order, a hunt): a spear if one is carried (its reach is the longest), else
        /// the best blow there is.</summary>
        string ArmForChosenFight()
        {
            if (HeldTool() != EnumTool.Spear && BagFind(stack => stack.Collectible.Tool == EnumTool.Spear) >= 0)
                Equip(stack => stack.Collectible.Tool == EnumTool.Spear);
            if (HeldTool() == EnumTool.Spear) return CodeOf(bot.RightHandItemSlot?.Itemstack);
            return TakeBestWeapon();
        }

        /// <summary>It swings at the body, and the body has seen it (CombatSkill.cs: after its reaction).</summary>
        bool SwingingAtBody(Entity foe)
            => SwingNoticed(foe);

        bool MeleeLineClear(Vec3d from, Vec3d to) => SightClear(from, to) && LineMeets(from, to, null) == null;

        /// <summary>The reach of what is in the right hand, as the game measures a player's blow: from the weapon to the
        /// nearest point of the target's box (a spear 3.5, bare hands and most tools the default 1.5).</summary>
        float WeaponRange()
        {
            ItemStack st = bot.RightHandItemSlot?.Itemstack;
            float r = GlobalConstants.DefaultAttackRange;
            if (st != null) try { r = st.Collectible.GetAttackRange(st); } catch (Exception) { }
            return r;
        }

        /// <summary>Mob combat uses the item's own reach. Preserve the older player interaction outside this controller.</summary>
        double FightSlack() => fight?.Player == true ? Math.Max(0, 2.0 - WeaponRange()) : 0;

        /// <summary>Where a blow now would land on the foe: the nearest point of its box within the weapon's reach (+ slack),
        /// with no block between; null when it would not reach or would strike a wall.</summary>
        Vec3d BlowTarget(Entity foe, double slack = 0)
        {
            if (foe == null || !foe.Alive || !foe.IsInteractable || foe.ServerPos.Dimension != bot.ServerPos.Dimension || foe.SelectionBox == null) return null;
            Vec3d from = MeleeOrigin(bot.ServerPos.XYZ);
            Vec3d hit = NearestBlowPoint(foe, from);
            if (from.DistanceTo(hit) > WeaponRange() + slack) return null;
            return MeleeLineClear(from, hit) ? hit : null;
        }

        Vec3d MeleeOrigin(Vec3d feet) => feet.AddCopy(0, bot.LocalEyePos.Y * 0.75, 0);

        static Vec3d NearestBlowPoint(Entity foe, Vec3d from)
        {
            Vec3d feet = foe.ServerPos.XYZ;
            Cuboidf box = foe.SelectionBox;
            double[] n = CombatMath.NearestOnBox(from.X, from.Y, from.Z, feet.X, feet.Y, feet.Z,
                box.X1, box.Y1, box.Z1, box.X2, box.Y2, box.Z2);
            return new Vec3d(n[0], n[1], n[2]);
        }

        double MeleeApproachDistance(Entity foe)
        {
            double ordinary = Math.Max(1.2, BlowReach() - 0.8);
            if (foe.SelectionBox == null || foe is EntityPlayer) return ordinary;
            Vec3d from = MeleeOrigin(bot.ServerPos.XYZ), hit = NearestBlowPoint(foe, from);
            return CombatMath.ApproachDistance(WeaponRange(), Math.Abs(from.Y - hit.Y),
                Math.Min(foe.SelectionBox.XSize, foe.SelectionBox.ZSize) / 2, ordinary);
        }

        /// <summary>Keep control of the feet during the windup and recovery. Contact still needs the weapon's reach
        /// and an unobstructed line when the swing finishes.</summary>
        IEnumerable<object> MeleeRound(Fight f, bool wolf)
        {
            Entity foe = f.Foe;
            ItemSlot hand = bot.RightHandItemSlot;
            ItemStack weapon = hand.Itemstack;
            EnumTool? tool = weapon?.Collectible.Tool;
            string animation = tool == EnumTool.Axe ? "axechop" : "breakhand";
            // A blade and a spear are swung as a player is seen to swing them (the item's own: falx, spearhit).
            if (tool == EnumTool.Sword || tool == EnumTool.Spear)
                animation = weapon.Collectible.GetHeldTpHitAnimation(hand, bot) ?? animation;
            PlayAnim(animation);
            try
            {
                foreach (object step in CombatStep(f, 0.45, wolf: wolf, windingUp: true)) yield return step;
                StrikeWhoIsThere(f);
                foe = f.Foe;
                if (foe.Alive && hand.Itemstack == weapon)
                {
                    f.Blows++;
                    if (BlowTarget(foe, FightSlack()) != null)
                    {
                        f.WalkFails = 0;
                        LandFightBlow(f, hand, weapon, tool,
                            weapon == null ? 0.5f : Math.Max(0.5f, weapon.Collectible.GetAttackPower(weapon)));
                    }
                    else f.Misses++;
                }
            }
            finally
            {
                StopAnim(animation);
            }
            foreach (object step in CombatStep(f, 0.6, wolf: wolf)) yield return step;
        }

        // The player's 60 Hz movement vector, including the sprint factor applied in GetWalkSpeedMultiplier.
        // Combat writes this vector directly, so keep the Sprint flag clear.
        double CombatSprintSpeed() => GlobalConstants.BaseMoveSpeed * GlobalConstants.OverallSpeedMultiplier *
            GlobalConstants.SprintSpeedMultiplier / 60.0;

        const double WindupStepLook = 0.4;
        const double PressInside = 0.6;         // a retreating shooter is followed this far inside the approach distance

        /// <summary>The blow would land from here, but a step along <paramref name="away"/> puts a block in its line, and
        /// the creature is not swinging (its swing is always stepped out of, the blow lost or not).</summary>
        bool StepHidesBlow(Entity foe, Vec3d away)
        {
            if (SwingNoticed(foe)) return false;
            Vec3d from = MeleeOrigin(bot.ServerPos.XYZ.AddCopy(away.X * WindupStepLook, 0, away.Z * WindupStepLook));
            return !MeleeLineClear(from, NearestBlowPoint(foe, from)) && BlowTarget(foe, FightSlack()) != null;
        }

        IEnumerable<object> CombatStep(Fight f, double duration, bool wolf = false, bool routeOnly = false, bool windingUp = false,
            bool flee = false)
        {
            bool moving = false;
            bool stepped = false;
            Vec3d start = bot.ServerPos.XYZ;
            double until = Seconds + duration;
            try
            {
                while (f.Foe.Alive && Seconds < until && (!routeOnly || f.TerrainRoute != null))
                {
                    FaceTowards(f.Foe.ServerPos.XYZ);
                    TraceFoe(f.Foe);            // (the eye's memory of it: CombatSkill.cs SeenFoe)
                    if (wolf)
                    {
                        if (f.Foe.OnGround)
                        {
                            f.WolfJumpHeading = null;
                            f.WolfJumpDodged = false;
                        }
                    }
                    double speed;
                    // With every foe counted (CombatField.cs): a shot on the way at the body, then the reach of the others.
                    Vec3d dodge = routeOnly || ShooterOnBody(f) == null || !bot.OnGround || bot.FeetInLiquid ? null : IncomingShotDodge(f);
                    double others = OthersRetreatSpeed(f);
                    if (others > 0 || dodge != null) f.TerrainRoute = others > 0 ? null : f.TerrainRoute;
                    if (flee)
                        speed = CombatSprintSpeed();
                    else if (wolf)
                        // A player's sprint (0.05): a wolf runs at 0.045 — at 1.6 walk (0.04) it closed in on every retreat.
                        speed = f.TerrainRoute != null || AimsAt(f.Foe, bot) ? CombatSprintSpeed() : 0;
                    else if (f.TerrainRoute != null)
                        speed = CombatSprintSpeed();
                    else if (f.Player)
                        speed = windingUp ? 0 : WalkSpeed;
                    else
                        speed = MeleeRetreatSpeed(f.Foe, windingUp ? until - Seconds : 0);
                    if (others > speed) speed = others;
                    Vec3d away;
                    if (dodge != null)
                    {
                        away = dodge;
                        speed = CombatSprintSpeed();
                    }
                    else away = speed > 0 ? CombatDirection(f, wolf, routeOnly, flee) : null;
                    if (away != null && windingUp && !wolf && !flee && others <= 0 && dodge == null && StepHidesBlow(f.Foe, away))
                    {
                        speed = 0;      // at a corner: stand out for the blow, back round it while the arm recovers
                        away = null;
                    }
                    // Cornered (CombatSafety.cs): a step out of its reach wanted, it near, and no footing for one.
                    if (away != null || speed <= 0) f.NoLaneSince = -1;
                    else if (bot.OnGround && HorizDist(bot.ServerPos.XYZ, f.Foe.ServerPos.XYZ) <= BlowReach() + 0.65)
                    {
                        // (one streak over the steps that follow each other; not over a walk or a wait between them)
                        if (f.NoLaneSince < 0 || Seconds - f.NoLaneSeen > CorneredGap) f.NoLaneSince = Seconds;
                        f.NoLaneSeen = Seconds;
                    }
                    // A shooter backs off from whoever comes: after it through the swing and the recovery, as a player
                    // strikes on the run (p3 bowtorn: stood 1.05 s at each blow, it was out of reach by the contact).
                    bool pressing = false;
                    if (away == null && speed <= 0 && !f.Player && f.Unsafe == null)
                    {
                        away = (wolf ? null : ShooterPressLane(f)) ?? FollowThroughLane(f, windingUp);
                        if (StepIntoOther(f, away, 0.8)) away = null;       // after it, but not into the next one's reach
                        if (away != null)
                        {
                            pressing = true;
                            speed = CombatSprintSpeed();
                        }
                    }
                    if (away != null)
                    {
                        if (!moving) TakeControls();
                        moving = true;
                        if (!pressing) stepped = true;
                        combatBackstepping = true;
                        bot.ServerControls.Forward = true;
                        bot.ServerControls.Sprint = false;
                        bot.ServerControls.WalkVector.Set(away.X * speed, 0, away.Z * speed);
                    }
                    else if (moving)
                    {
                        ReleaseControls();
                        moving = false;
                        combatBackstepping = false;
                        combatStepWaypoint = null;
                    }
                    yield return null;
                }
            }
            finally
            {
                combatBackstepping = false;
                combatStepWaypoint = null;
                if (moving) ReleaseControls();
            }
            if (stepped && bot != null && HorizDist(bot.ServerPos.XYZ, start) > 0.2)
            {
                if (wolf) f.WolfManeuvers++;
                else f.Backsteps++;
            }
        }

        const double FollowInside = 0.35;       // a foe going off is kept this far inside the weapon's reach through a swing

        /// <summary>The way after a foe that walks out of the swing begun, as a player keeps on it till the blow lands (22.11
        /// elder boar: it strolled aside, the body struck the air standing right behind it). Not at one that is striking;
        /// after the blow only while it does not come at the body.</summary>
        Vec3d FollowThroughLane(Fight f, bool windingUp)
        {
            Entity foe = f.Foe;
            if (!bot.OnGround || bot.FeetInLiquid || foe.SelectionBox == null || SwingingAtBody(foe)) return null;
            if (!windingUp && PursuingBody(foe)) return null;
            Vec3d feet = bot.ServerPos.XYZ, enemy = foe.ServerPos.XYZ, from = MeleeOrigin(feet);
            Vec3d near = NearestBlowPoint(foe, from);
            if (from.DistanceTo(near) <= Math.Max(0.5, WeaponRange() - FollowInside)) return null;
            if (HorizDist(from, near) < 0.2) return null;
            return CombatLane(feet, Math.Atan2(enemy.Z - feet.Z, enemy.X - feet.X), 0.6);
        }

        /// <summary>The way on after a shooter that is not striking, till well within the weapon's reach; null: none.</summary>
        Vec3d ShooterPressLane(Fight f)
        {
            Entity foe = f.Foe;
            if (!bot.OnGround || bot.FeetInLiquid || !RangedOpponent(foe) || SwingingAtBody(foe)) return null;
            Vec3d feet = bot.ServerPos.XYZ, enemy = foe.ServerPos.XYZ;
            if (HorizDist(feet, enemy) <= Math.Max(1.2, MeleeApproachDistance(foe) - PressInside)) return null;
            return CombatLane(feet, Math.Atan2(enemy.Z - feet.Z, enemy.X - feet.X), 0.9);
        }

        Vec3d CombatDirection(Fight f, bool wolf, bool routeOnly, bool flee = false)
        {
            combatStepWaypoint = null;
            if (!bot.OnGround || bot.FeetInLiquid)
            {
                f.TerrainRoute = null;
                return null;
            }
            Entity foe = f.Foe;
            Vec3d feet = bot.ServerPos.XYZ;
            Vec3d enemy = foe.ServerPos.XYZ;
            Vec3d next = FollowCombatRoute(f, feet, enemy);
            if (next != null || routeOnly) return next;
            // Several of them (a leap of the struck wolf is still stepped across): the way by all, not off the one alone.
            if ((!wolf || foe.OnGround) && (Crowded(f) || !flee && Straying(f) || flee && Grouped(f) && mates.Count > 0))
            {
                Vec3d by = GroupWay(f, feet, TicksLate ? 1.8 : 0.9, !flee);
                if (by != null) return by;
            }
            double dx = feet.X - enemy.X, dz = feet.Z - enemy.Z;
            double distance = Math.Sqrt(dx * dx + dz * dz);
            if (distance < 0.01 || (wolf || f.Player) && distance > BlowReach() + 0.65) return null;
            double heading = Math.Atan2(dz, dx);
            double lookAhead = wolf ? (TicksLate ? 2.7 : 1.35) : (TicksLate ? 1.8 : 0.9);
            if (wolf)
            {
                // A jump leads its target, so step out of the wolf's actual line of travel.
                Vec3d velocity = foe.ServerPos.Motion;
                if (!foe.OnGround && !f.WolfJumpHeading.HasValue && LeapNoticed(f))
                    f.WolfJumpHeading = CombatMath.JumpDodgeHeading(dx, dz, velocity.X, velocity.Z, f.WolfSide);
                if (f.WolfJumpHeading.HasValue)
                {
                    double jumpHeading = f.WolfJumpHeading.Value;
                    Vec3d dodge = CombatLane(feet, jumpHeading, lookAhead);
                    if (dodge == null)
                    {
                        jumpHeading += Math.PI;
                        dodge = CombatLane(feet, jumpHeading, lookAhead);
                    }
                    if (dodge != null)
                    {
                        f.WolfJumpHeading = jumpHeading;
                        if (!f.WolfJumpDodged) f.WolfJumpDodges++;
                        f.WolfJumpDodged = true;
                        return dodge;
                    }
                }
                // At biting distance, first get clear. A wide circle here keeps the body within contact for too long.
                if (distance < 2.95)
                {
                    Vec3d clear = CombatLane(feet, heading, lookAhead);
                    if (clear != null) return clear;
                }
                double angle = distance < 3.1 ? 0.4 : 0.95;
                Vec3d side = CombatLane(feet, heading + f.WolfSide * angle, lookAhead);
                if (side != null) return side;
                side = CombatLane(feet, heading - f.WolfSide * angle, lookAhead);
                if (side != null)
                {
                    f.WolfSide = -f.WolfSide;
                    return side;
                }
            }
            // The way back with the most room (CombatMath.ChooseRetreat): in a yard, along its wall and around, not into a
            // corner. Looked over five times a second; in between the same angle off straight away while it has footing.
            if (Seconds < f.RoomUntil)
            {
                Vec3d kept = CombatLane(feet, heading + f.RoomOffset, lookAhead);
                if (kept != null) return kept;
            }
            double[] offsets = CombatMath.RoomOffsets, free = new double[offsets.Length];
            for (int i = 0; i < offsets.Length; i++) free[i] = CombatFree(feet, heading + offsets[i], RoomLook);
            int pick = CombatMath.ChooseRetreat(offsets, free, lookAhead, RoomLook, f.RoomSide);
            if (pick >= 0)
            {
                f.RoomOffset = offsets[pick];
                f.RoomUntil = Seconds + 0.2;
                if (offsets[pick] != 0) f.RoomSide = Math.Sign(offsets[pick]);
                return CombatLane(feet, heading + offsets[pick], lookAhead) ?? new Vec3d(Math.Cos(heading + offsets[pick]), 0, Math.Sin(heading + offsets[pick]));
            }
            f.RoomUntil = 0;
            if (Seconds < f.TerrainRetryAt) return null;
            f.TerrainRetryAt = Seconds + 0.4;
            f.TerrainRoute = FindCombatRoute(feet, enemy);
            f.TerrainWaypoint = 0;
            if (f.TerrainRoute == null) return null;
            f.TerrainUntil = Seconds + 1.6;
            f.TerrainRoutes++;
            FightLog("terrain retreat: " + string.Join(" -> ", f.TerrainRoute.ConvertAll(point => P(point))));
            return FollowCombatRoute(f, feet, enemy);
        }

        const double RoomLook = 4;

        /// <summary>How far the body could run along the heading on footing of its own level (up to <paramref name="cap"/>).</summary>
        double CombatFree(Vec3d feet, double heading, double cap)
        {
            double x = Math.Cos(heading), z = Math.Sin(heading), ahead = 0.225;
            double y = feet.Y;
            for (; ahead <= cap; ahead += 0.225)
                if (!CombatGround(new Vec3d(feet.X + x * ahead, y, feet.Z + z * ahead), ref y)) return ahead - 0.225;
            return cap;
        }

        Vec3d CombatLane(Vec3d feet, double heading, double lookAhead)
        {
            double x = Math.Cos(heading), z = Math.Sin(heading);
            // Check the corridor as well as the landing point. The ground may go a block up or down (a slope: it is walked).
            double y = feet.Y;
            for (double ahead = 0.225; ahead <= lookAhead; ahead += 0.225)
                if (!CombatGround(new Vec3d(feet.X + x * ahead, y, feet.Z + z * ahead), ref y)) return null;
            return new Vec3d(x, 0, z);
        }

        static readonly double[] GroundSteps = { 0, 0.5, -0.5, 1, -1 };

        /// <summary>Footing at the point, or a step of a block at most above or below it; <paramref name="y"/>: that footing's height.</summary>
        bool CombatGround(Vec3d at, ref double y)
        {
            foreach (double by in GroundSteps)
            {
                // Whole and half blocks: off the level only onto those.
                double level = by == 0 ? at.Y : Math.Round((at.Y + by) * 2) / 2;
                if (!CombatFooting(new Vec3d(at.X, level, at.Z))) continue;
                y = level;
                return true;
            }
            return false;
        }

        bool CombatFooting(Vec3d feet)
        {
            IBlockAccessor blocks = sapi.World.BlockAccessor;
            return CombatSupport(blocks, feet) &&
                !combatTerrain.IsColliding(blocks, bot.CollisionBox, feet.AddCopy(0, 0.04, 0), false);
        }

        bool CombatSupport(IBlockAccessor blocks, Vec3d feet)
        {
            BlockPos cell = feet.AsBlockPos;
            return blocks.GetChunk(cell.X >> 5, cell.Y >> 5, cell.Z >> 5) != null &&
                !blocks.GetBlock(cell, BlockLayersAccess.Fluid).IsLiquid() &&
                combatTerrain.IsColliding(blocks, CombatFoot, feet.AddCopy(0, -0.18, 0), false);
        }

        void GuardCombatBackstep()
        {
            if (!combatBackstepping) return;
            EntityControls controls = bot.ServerControls;
            Vec3d walk = controls.WalkVector;
            Vec3d feet = bot.ServerPos.XYZ;
            Vec3d motion = bot.ServerPos.Motion;
            // At 30 Hz the next physics step carries almost two units of the engine's 60 Hz motion.
            // Brake a deliberate step before it runs off the floor. A recent hit can still knock the body over.
            double ground = feet.Y;
            if (bot.OnGround && fight != null && Seconds - struckAt > 0.2 &&
                motion.X * motion.X + motion.Z * motion.Z > 0.0001 &&
                !CombatSupport(sapi.World.BlockAccessor, feet.AddCopy(motion.X * 2, 0, motion.Z * 2)) &&
                !CombatGround(feet.AddCopy(motion.X * 2, 0, motion.Z * 2), ref ground))
            {
                motion.X = 0;
                motion.Z = 0;
            }
            double speed = Math.Sqrt(walk.X * walk.X + walk.Z * walk.Z);
            if (speed <= 0) return;
            double ahead = 0.45;
            if (combatStepWaypoint != null)
            {
                double remaining = ((combatStepWaypoint.X - feet.X) * walk.X + (combatStepWaypoint.Z - feet.Z) * walk.Z) / speed;
                ahead = Math.Min(ahead, remaining);
            }
            if (ahead <= 0.1 || !CombatGround(feet.AddCopy(walk.X / speed * ahead, 0, walk.Z / speed * ahead), ref ground))
            {
                controls.Forward = false;
                walk.Set(0, 0, 0);
            }
        }
    }
}
