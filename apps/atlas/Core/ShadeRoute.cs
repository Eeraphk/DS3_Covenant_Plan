using System.Linq;

namespace EmberAtlas
{
    internal sealed partial class Planner
    {
        // Community route, opt-in for this journey only. No inventory item
        // proves a temporary hostility, an invasion or successful absolution.
        readonly bool needsShadePair;
        public bool ShadeSelected {get;}
        public bool ShowShadeOption=>needsShadePair || ShadeSelected;
        public bool ShadeCombined {get;private set;}
        public string ShadeNote {get;private set;}="默认分两周目获取。勾选后需暂时惹怒尤莉雅，再赎罪恢复友好。此方法尚未实测。";
        public string ShadeRecovery=>NeedsPeace?"请到罪业女神像赎罪，确认尤莉雅恢复友好。":"";

        // Descriptions and the planner share the same six rewards. Unknown
        // inventory and items already recorded as collected do not count as missing.
        bool MissingShadePair()
        {
            var rewards=map.Quests.Single(q=>q.Id=="Q15").Rewards;
            bool Missing(string gate)=>rewards.Any(id=>!Has(id) && items[id].Status==State.Missing &&
                map.Drops[id].Gates.Contains(gate));
            return Missing("pale") && (Missing("paleSet") || Missing("paleInv"));
        }
        bool Trial=>Current && ShadeCombined;
        bool TrialStarted=>Done("shadeStart1") || Done("shadeStart2") || Done("shadePeace1") || Done("shadePeace2");
        public bool NeedsPeace=>Passed("shadeStart1") && !Passed("shadePeace1") ||
            Passed("shadeStart2") && !Passed("shadePeace2");
        static bool TrialNode(string key)=>key.StartsWith("shadeStart") || key.StartsWith("shadePeace");
        bool LondorHostile=>Done("healSigil") ||
            (Done("paleInv") || Done("pale2") || Done("paleSet")) && !TrialStarted;
        // Keep a saved choice cancellable, without delaying the normal route once only one side is missing.
        bool ReserveShade=>TrialStarted || (ShadeSelected && needsShadePair);
        bool ShadeLocked=>Current && ReserveShade && !Trial;

        void SelectShade()
        {
            if(!Current) return;
            ShadeCombined=false;
            if(!ShadeSelected)
            {
                if(TrialStarted) ShadeNote=NeedsPeace?ShadeRecovery:"已保留本轮记录，暂不安排新的敌对步骤。";
                return;
            }
            string reason="";
            if(!needsShadePair && !TrialStarted)
                reason="无需同时补动作和装备，可取消勾选。";
            else if(hero.Ending=="usurp" || marry || shelter || Active("morion") || Active("yuriaEnd") ||
                Done("pilgrim") || Done("wedding") || Done("saveAnri") || Active("wedding") ||
                hero.PinnedQuests.Contains("Q01") || hero.PinnedQuests.Contains("Q02"))
                reason="与尤莉雅或安里的任务冲突。";
            else if(LondorHostile || player?.KeysUncertain==true || player!=null && !CanRead ||
                player?.UnclearItems.Contains(0x400001ea)==true || Conflicting("watchers") || Conflicting("pontiff"))
                reason="请先核对尤莉雅和本轮进度。";
            else if(!Active("paleSet") && !Active("paleInv") && !(TrialStarted && Active("pale")))
                reason="本轮没有待办的白影入侵。";
            else if(Done("watchers") && !Done("paleInv") || Done("pontiff") && !Done("pale2") && Active("paleSet") ||
                Done("watchers") && !Done("yuria") || Done("pale2") && !Done("paleInv") ||
                Done("shadePeace1") && !Done("paleInv") || Done("shadePeace2") && !Done("pale2"))
                reason="请核对招募和入侵记录，错过的留到下周目。";
            else if(new[]{"shadeStart1","shadePeace1","paleInv","shadeStart2","shadePeace2","pale2"}.Any(Delayed))
                reason="有白影步骤已延后。";
            ShadeCombined=reason=="";
            // A hidden, deferred travel step may preclude the second invasion.
            // Never add the first hostility to a gesture-only remainder.
            if(ShadeCombined && Active("paleSet") && Obstacle("paleSet")!="")
            {
                reason="本轮无法完成两次入侵。";
                ShadeCombined=false;
            }
            ShadeNote=ShadeCombined?
                (NeedsPeace?ShadeRecovery:"每次赎罪后，先确认尤莉雅恢复友好。")+"此方法尚未实测。":
                ShadeRecovery+"本轮未启用。"+reason;
        }

        // A recorded encounter may outlive its reward goal (item detected,
        // settings changed, or a previous confirmation undone). Keep the
        // restoration check without ever scheduling a new hostile encounter.
        void RestoreShadeChecks()
        {
            if(!Current || !TrialStarted || EmptyTracking) return;
            if(Done("shadeStart1") && Done("paleInv") && !Done("shadePeace1") && !Delayed("shadePeace1"))
                Place("shadePeace1",true);
            if(Done("shadeStart2") && Done("pale2") && !Done("shadePeace2") && !Delayed("shadePeace2"))
                Place("shadePeace2",true);
        }

        string[] TrialPath()
        {
            var list=new System.Collections.Generic.List<string>{"yoel","yuria","shadeStart1","paleInv","shadePeace1"};
            bool later=HasNode("duel") && !HasNode("pale");
            if(!later) list.Add("pale");
            if(HasNode("pale2") || HasNode("paleSet") || HasNode("shadeStart2"))
                list.AddRange(new[]{"shadeStart2","pale2","shadePeace2","paleSet"});
            if(later) list.Add("duel");
            return list.ToArray();
        }
    }
}
