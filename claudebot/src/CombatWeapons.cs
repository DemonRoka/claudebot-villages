using System;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// The weapon of a fight the mind chose (attack with=blade|knife|spear|bow|sling|throw). blade, knife and spear: that
    /// weapon for the blows. bow, sling and throw: loosed at the foe while it is off, the legs backing as a player backs while he
    /// draws (the game lets one walk with a drawn bow; the sprint only between shots); close up, the best weapon for a blow.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double VolleyMin = 4.0;           // nearer: blows
        const double VolleyAbort = 2.2;         // the draw given up: it is on the body
        const double VolleyChase = 48;          // one that flees is followed this far

        // Loosed from no farther: nearer than the weapon carries, so it still is in reach when the draw is over.
        static double VolleyFrom(string kind) => kind == "bow" ? 27 : kind == "sling" ? 19 : 12;

        // Backed off from till this far.
        static double VolleyRoom(string kind) => kind == "bow" ? 14 : kind == "sling" ? 12 : 8;

        bool backingOff;

        static string VolleyOf(string weapon)
            => weapon == "bow" || weapon == "sling" ? weapon : weapon == "throw" ? "spear" : null;

        static bool IsBlade(ItemStack st) => st?.Collectible?.Tool == EnumTool.Sword;

        static bool IsKnife(ItemStack st) => st?.Collectible?.Tool == EnumTool.Knife;

        static bool IsSpear(ItemStack st) => st?.Collectible?.Tool == EnumTool.Spear;

        /// <summary>Why the weapon asked for cannot be fought with, or null.</summary>
        string ChosenWeaponWhyNot(string weapon, bool player)
        {
            if (weapon == null) return null;
            string kind = VolleyOf(weapon);
            if (kind != null)
            {
                if (player) return "no shots at a player: with= is blade, knife or spear";
                return RangedReady(kind) == null ? RangedLack(kind) : null;
            }
            if (weapon != "blade" && weapon != "knife" && weapon != "spear") return "with= is blade, knife, spear, bow, sling or throw";
            System.Func<ItemStack, bool> match = weapon == "blade" ? (System.Func<ItemStack, bool>)IsBlade
                : weapon == "knife" ? (System.Func<ItemStack, bool>)IsKnife : IsSpear;
            if (match(bot.RightHandItemSlot?.Itemstack) || BagFind(match) >= 0 || match(bot.LeftHandItemSlot?.Itemstack)) return null;
            return weapon == "blade" ? "I carry no blade (a falx)" : weapon == "knife" ? "I carry no knife" : "I carry no spear";
        }

        /// <summary>The weapon asked for into the hand; its code.</summary>
        string ArmWith(string weapon)
        {
            string kind = VolleyOf(weapon);
            if (kind != null) EquipRanged(kind);
            else if (weapon == "blade") Equip(IsBlade);
            else if (weapon == "knife") Equip(IsKnife);
            else Equip(IsSpear);
            return CodeOf(bot.RightHandItemSlot?.Itemstack);
        }

        /// <summary>What to loose at the foe now in a fight of a chosen ranged weapon, or null (blows then).</summary>
        string VolleyNow(Fight f, double d)
        {
            if (f.Volley == null || f.Player || f.Unsafe != null || d <= VolleyMin || SwingingAtBody(f.Foe)) return null;
            if (d > VolleyFrom(f.Volley) || !CanVolley(f)) return null;
            return AimNow(f.Volley, f.Foe).WhyNot == null ? f.Volley : null;
        }

        bool CanVolley(Fight f)
        {
            if (RangedReady(f.Volley) == null) return false;
            // The last spear stays in the hand, unless there is a blade to fight on with.
            return f.Volley != "spear" || CountCarried(st => RangedKind(st) == "spear") >= 2 || BagFind(IsBlade) >= 0
                || IsBlade(bot.RightHandItemSlot?.Itemstack);
        }

        /// <summary>Its turn for blows (on the body, or nothing left to loose): what was held for shooting gives way to
        /// the best weapon for one; while it only comes or goes, the shooting one stays in the hand.</summary>
        void TakeSidearm(Fight f, double d)
        {
            if (f.Volley == null) return;
            if (f.Unsafe == null && d > VolleyMin && !SwingingAtBody(f.Foe) && CanVolley(f))
            {
                EquipRanged(f.Volley);
                return;
            }
            ItemStack held = bot.RightHandItemSlot?.Itemstack;
            if (held == null || RangedKind(held) == f.Volley) f.With = TakeBestWeapon() ?? f.With;
        }

        bool VolleyTooClose(Fight f) => HorizDist(bot.ServerPos.XYZ, f.Foe.ServerPos.XYZ) < VolleyAbort || OtherPresses(f);

        /// <summary>One tick of backing from the foe, facing it: at a walk while drawing, at the sprint between shots.</summary>
        void BackOff(Fight f, bool drawing)
        {
            Entity foe = f.Foe;
            Vec3d feet = bot.ServerPos.XYZ, enemy = foe.ServerPos.XYZ;
            Vec3d lane = null;
            if (foe.Alive && bot.OnGround && !bot.FeetInLiquid && HorizDist(feet, enemy) < VolleyRoom(f.Volley))
            {
                double away = Math.Atan2(feet.Z - enemy.Z, feet.X - enemy.X);
                lane = (Crowded(f) ? GroupWay(f, feet, 0.9, false) : null)
                    ?? CombatLane(feet, away, 0.9) ?? CombatLane(feet, away + 0.7 * f.RoomSide, 0.9)
                    ?? CombatLane(feet, away - 0.7 * f.RoomSide, 0.9);
            }
            if (lane == null)
            {
                StopBackingOff();
                FaceTowards(enemy);
                return;
            }
            if (!backingOff) TakeControls();
            backingOff = true;
            combatBackstepping = true;          // (GuardCombatBackstep: never off an edge)
            FaceTowards(enemy);
            double speed = drawing ? WalkSpeed : CombatSprintSpeed();
            bot.ServerControls.Forward = true;
            bot.ServerControls.Sprint = false;
            bot.ServerControls.WalkVector.Set(lane.X * speed, 0, lane.Z * speed);
        }

        void StopBackingOff()
        {
            if (!backingOff) return;
            backingOff = false;
            combatBackstepping = false;
            if (bot != null) ReleaseControls();
        }
    }
}
