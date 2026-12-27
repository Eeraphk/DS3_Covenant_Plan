using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    // A stage says when to make a stop on this route. It is neither proof of
    // completion nor a requirement to have lit the named bonfire.
    internal static class QuestTiming
    {
        static readonly Dictionary<string,string> Returns=new Dictionary<string,string>{
            {"hawkGift","深渊监视者"},{"hawkShield","深渊监视者"},{"leon","高墙边塔"},{"orb","颓旧桥端"},{"yuria","高墙下方"},{"londorBook","高墙下方"},
            {"paleShop","高墙下方"},{"paleSoul","高墙下方"},{"healSigil","高墙下方"},
            {"shadeStart1","法兰要塞"},{"shadePeace1","要塞遗迹"},{"shadeStart2","离街废屋"},{"shadePeace2","离街废屋"},
            {"raid1","不死聚落"},{"raidBoss","不死聚落"},{"firstback","不死聚落"},{"ludleth","游魂穴居地"},
            {"sirris","路半边寨"},{"bow","法兰老狼"},{"seller","要塞遗迹"},{"morionPact","磔罚森林"},
            // After the Sage, detour to the Cathedral before returning to Keep Ruins.
            {"tongue","结晶老者"},
            {"anri2","幽邃主教群"},{"hawkRing","净身小教会"},{"trap","净身小教会"},
            {"horaceSet","废弃地下墓地"},{"blackIronSet","恶魔遗迹"},
            {"anriSword","亚诺尔隆德"},{"anriHollow","亚诺尔隆德"},{"anriSet","亚诺尔隆德"},
            {"hodrickLoot","吞噬神明的艾尔德利奇"},{"sunlessSet","孪生王子"},
            {"morneSet","猎龙铠甲"},{"leonSet","罪业之都"},{"shiraSet","费莲诺尔寝房"},
            {"cage","老恶魔王"},{"bridgeLoot","幽儿希卡教会"},{"raid2","伊鲁席尔街道"},
            {"return2","教宗沙力万"},{"kitchen","教宗沙力万"},{"paleSet","离街废屋"},
            {"hodrick","吞噬神明的艾尔德利奇"},{"karla","罪业之都"},{"quelanaBook","罪业之都"},{"graveBook","罪业之都"},
            {"darkTomes","罪业之都"},{"grass","大钟楼"},{"hawk","大钟楼"},
            {"morne","猎龙铠甲"},{"scholar","大书库"},{"raid3","大书库"},
            {"oath","孪生王子"},{"coat","孪生王子"},{"morion","孪生王子"},
            {"heyselGrub","巨人尤姆"},{"eyes","英雄古达"},{"blackOrb","罪业之都"},{"leonEnd","罪业之都"},
            {"yuriaEnd","初始之火的火炉"},
            {"painting","吊桥近窟"},{"attic","芙莉德修女"},{"crowGift","芙莉德修女"},
            {"shiraEnd","吞噬黑暗的米狄尔"},{"hagLoot","费莲诺尔寝房"}
        };
        public static string Stage(Road n)=>Returns.TryGetValue(n.Id,out var fire)?fire:n.Fire;
        public static string Location(string stage,string fire,string alternate)=>alternate!=""?fire+" 或 "+alternate:
            stage==fire?fire:Itinerary.Area(stage)+"阶段 · "+fire;
    }

    internal sealed partial class Planner
    {
        // Keep a snapshot of the current route. The allocator reuses its workspace
        // when previewing extra journeys. Never read that workspace from a view.
        readonly Dictionary<string,Step> currentActions=new Dictionary<string,Step>();
        static void Require(Step child,string key)
        {
            if(!child.Predecessors.Contains(key))
                child.Predecessors=child.Predecessors.Concat(new[]{key}).ToArray();
        }

        // Only link work already selected for this lap. A suggested order must not
        // enroll unrelated quests or reserve the same boss in a different journey.
        void OrderEncounters(int number,Dictionary<string,Step> actions)
        {
            OrderOutings(actions);
            foreach(var step in actions.Values)
            {
                // OrderOutings binds the dungeon only for a viable or active rescue.
                if(step.Key=="raid2" || step.Key=="return2") continue;
                var limit=RouteMarker(roads[step.Key],step.Timing,actions.ContainsKey);
                if((limit.Kind==LimitKind.Hard || limit.Kind==LimitKind.Suggested) &&
                    actions.TryGetValue(limit.Event,out var gate) && gate.Order>step.Order)
                    Require(gate,step.Key);
            }
            if(actions.ContainsKey("scroll"))
            {
                // The game counts victories after recruitment. Hand in the first
                // scroll before the next planned fight, without guessing a counter.
                int start=actions.TryGetValue("orbeck",out var teacher)?teacher.Order:0;
                var next=actions.Values.Where(s=>bosses.Contains(s.Key) && s.Order>start &&
                    s.Key!="gundyr" && s.Key!="vordt").OrderBy(s=>s.Order).FirstOrDefault();
                if(next!=null) Require(next,"scroll");
            }
            // A deferred battle moves its summon, its drops and any later hand-ins.
            var rows=Steps.Where(s=>s.Lap==number).ToDictionary(s=>s.Key);
            var seen=new HashSet<string>();
            void Order(Step s)
            {
                if(!seen.Add(s.Key)) return;
                foreach(string id in s.Predecessors)
                {
                    var parent=rows[id];
                    Order(parent);
                    if(s.Order<=parent.Order) s.Order=parent.Order+1;
                }
            }
            foreach(var step in rows.Values) Order(step);
        }
        // Optional stories may have been inserted after the primary pass. Bind
        // shared safeguards only when both actions exist in the same journey.
        void BindTiming(int number)
        {
            var actions=Steps.Where(s=>s.Lap==number && s.Item==null).ToDictionary(s=>s.Key);
            void Follow(string key,string before)
            {
                if(!actions.TryGetValue(key,out var step) || !actions.TryGetValue(before,out var parent) ||
                    step.Predecessors.Contains(before) || parent.Order>=step.Order ||
                    IsOfferingVisit(key) && !step.Optional && parent.Optional) return;
                step.Predecessors=step.Predecessors.Concat(new[]{before}).ToArray();
            }
            OrderEncounters(number,actions);
            Follow("ashes","giant");
            Follow("rosaria","patches");
            Follow("hawkGift","hawkTalk");
            Follow("painter","attic");
            if(actions.ContainsKey("oath")) Follow("twins","hodrick");
            if(actions.ContainsKey("shiraEnd")) Follow("midir","shira");
            Follow("healSigil","londorBook");
            Follow("shadeStart1","londorBook");
            Follow("shadeStart2","pale");
            if(number==First && (ShadeCombined || TrialStarted) && actions.TryGetValue("duel",out var summon))
                summon.StageFire="离街废屋";
            Follow("saveAnri","londorBook");
            Follow("tongue","bow");
            Follow("pledge","bow");
            Follow("pledge30","bow");
            Follow("pledge30","tongue");
            Follow("pledge30","pledge");
            Follow("blackOrb","bow");
            Follow("blackOrb","tongue");
            Follow("blackOrb","pledge");
            Follow("blackOrb","pledge30");
            Follow("leonEnd","bow");
            Follow("pledge","tongue");
            // The first offering is enough for the time-limited summon. Move
            // the cumulative turn-ins behind it without making it a prerequisite.
            if(actions.TryGetValue("heysel",out var yellow))
            {
                int after=yellow.Order+2;
                foreach(string tier in new[]{"pledge","pledge30"})
                    if(actions.TryGetValue(tier,out var donation) && (!yellow.Optional || donation.Optional))
                    {
                        donation.Order=System.Math.Max(donation.Order,after);
                        foreach(var item in Steps.Where(s=>s.Lap==number && s.Item!=null && s.RewardGates.Contains(tier)))
                            item.Order=System.Math.Max(item.Order,donation.Order+1);
                        after=donation.Order+2;
                    }
            }
            Follow("leonEnd","tongue");
            OrderNest(number,actions);
            foreach(var step in actions.Values)
            {
                if(step.Key=="londorBook")
                {
                    if(actions.ContainsKey("healSigil")) step.Timing=TimingFor(roads["paleShop"]);
                    else if(actions.ContainsKey("saveAnri")) step.Timing=new QuestLimit("saveAnri","幽儿希卡教会",
                        "击倒教会里的巡礼者",LimitKind.Branch);
                }
                if(number==First) currentActions[step.Key]=step;
            }
            // Carry a deadline back through real prerequisites in the same
            // story only. Never propagate through an unrelated visit or boss.
            var byOrder=actions.Values.OrderByDescending(s=>s.Order).ToArray();
            foreach(var quest in map.Quests)
            {
                var path=new HashSet<string>(quest.Chain);
                foreach(var child in byOrder.Where(s=>path.Contains(s.Key)))
                {
                    var limit=child.Timing;
                    if(limit.Kind!=LimitKind.Hard && limit.Kind!=LimitKind.Suggested) continue;
                    foreach(var id in child.Predecessors.Where(path.Contains))
                    {
                        if(!actions.TryGetValue(id,out var parent) || parent.Group!="支线" || parent.Key==limit.Event ||
                           parent.Timing.Kind!=LimitKind.None || parent.Order>=roads[limit.Event].Rank) continue;
                        parent.Timing=new QuestLimit(limit.Event,limit.Fire,limit.Name,LimitKind.Suggested);
                    }
                }
            }
            // Resolve the display deadline once per action after the entire lap is bound.
            // Keep the allocation and the facts that can close an action independent.
            foreach(var step in actions.Values)
                step.RouteLimit=RouteMarker(roads[step.Key],step.Timing,actions.ContainsKey);
        }
        public Step Scheduled(Road n)=>currentActions.TryGetValue(n.Id,out var step)?step:null;
        public string Stage(Road n)
        {
            // If only the covenant reward was requested, the optional preview
            // of Leonhard's next visit must still respect the protected route.
            if(n.Id=="leonSet" && Scheduled(n)==null) return Stage(roads["leonEnd"]);
            if((n.Id=="pledge30" || n.Id=="blackOrb" || n.Id=="leonEnd") && Scheduled(n)==null &&
                (Scheduled(roads["pledge"])?.StageFire=="孪生王子" || Scheduled(roads["pledge30"])?.StageFire=="孪生王子"))
                return "孪生王子";
            if((ShadeCombined || TrialStarted) && n.Id=="duel") return "离街废屋";
            return Scheduled(n)?.StageFire??QuestTiming.Stage(n);
        }
        public string Location(Road n)=>QuestTiming.Location(Stage(n),n.Fire,n.AlternateFire);
        readonly Dictionary<string,string[]> previewNeeds=new Dictionary<string,string[]>();
        public string[] Pending(Road n)=>Scheduled(n)?.Predecessors??previewNeeds[n.Id];
        public string BeforeAction(Road n)
        {
            var pending=Pending(n);
            return pending.Length==0?"":"路线前置："+string.Join("、",pending.Select(k=>roads[k].Title));
        }
    }
}
