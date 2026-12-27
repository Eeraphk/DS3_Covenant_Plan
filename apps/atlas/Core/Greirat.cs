using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    internal sealed partial class Planner
    {
        static readonly string[] EarlyFights={"tree","sage","deacons","watchers","wolnir","oldking"};
        static readonly string[] RescueFights={"pontiff","oldking","aldrich","tree"};
        static readonly string[] LateFights={"yhorm","dancer","oceiros","champion","armour","wyvern","nameless","twins"};

        bool ThiefAshes=>Current && Carry(0x4000083f);
        bool RescueOpen()=>!Done("dungeon") && !Done("capital") && !Done("cell") && !Done("yhorm") &&
            !Done("raid3") && !PastEnd && !ThiefAshes;

        bool ProtectRescue(Dictionary<string,Step> actions)=>actions.TryGetValue("return2",out var back) &&
            (back.Lap!=First || !ThiefAshes) &&
            (!actions.TryGetValue("raid2",out var dispatch) || dispatch.OutingBoss!="");

        bool AvailableFight(string key)
        {
            if(Done(key) || Current && Conflicting(key)) return false;
            if(key=="aldrich" && Current && !Done("pontiff") && Conflicting("pontiff")) return false;
            return Obstacle(key)=="";
        }

        string FirstFight()
        {
            if(ThiefAshes) return "";
            var early=EarlyFights.Where(AvailableFight).ToArray();
            // Prefer a fight already on the route. Avoid spending the Pontiff before Irithyll.
            var normal=early.FirstOrDefault(nodes.ContainsKey) ?? early.FirstOrDefault() ??
                new[]{"pontiff","aldrich"}.FirstOrDefault(AvailableFight);
            if(normal!=null) return normal;
            var late=LateFights.Where(AvailableFight).ToArray();
            return late.FirstOrDefault(nodes.ContainsKey) ?? late.FirstOrDefault() ?? "";
        }

        string FirstForRoute()
        {
            if(Done("firstback") || Done("raidBoss")) return "";
            if(nodes.TryGetValue("raidBoss",out var check) && (check.OutingBoss!="" || check.NewVictory!=""))
                return check.OutingBoss;
            if(Done("raid1")) return hero.FirstOuting.FirstOrDefault()??"";
            return FirstFight();
        }

        string SecondFight(string first)=>RescueFights.FirstOrDefault(k=>k!=first && AvailableFight(k))??"";

        // Both the calendar and the route use the same snapshot. A reload after a kill
        // must not allocate another boss or count a victory from a previous journey.
        public void RecordOuting(string key,bool sent)
        {
            if(key!="raid1" && key!="raid2") return;
            var atStart=key=="raid1"?hero.FirstOuting:hero.SecondOuting;
            atStart.Clear();
            if(!sent || !currentActions.TryGetValue(key,out var action) || action.OutingBoss=="") return;
            atStart.Add(action.OutingBoss);
            if(CanRead) atStart.AddRange(bosses.Where(k=>k!=action.OutingBoss && !Passed(k) && !Conflicting(k)
                && k!="gundyr" && k!="vordt" && (key=="raid1" || k!="sage" && k!="deacons" && k!="watchers" && k!="wolnir")));
        }

        // Run while Place can still insert the route to a missing boss. Reuse an
        // existing boss and its rewards even when the outing was added as an extra.
        void PlanOutings()
        {
            void Reserve(string dispatch,string check,List<string> atStart)
            {
                if(!nodes.TryGetValue(check,out var back) || back.OutingBoss!="" || back.NewVictory!="") return;
                bool second=dispatch=="raid2";
                if(ThiefAshes || second && !RescueOpen()) return;
                nodes.TryGetValue(dispatch,out var send);
                string target="";
                if(Done(dispatch))
                {
                    // Legacy confirmations have no ordering evidence. Ask about the
                    // return first instead of requiring a second, potentially wasted kill.
                    if(atStart.Count==0) return;
                    back.NewVictory=atStart.FirstOrDefault(k=>bosses.Contains(k) && Done(k) && !Conflicting(k) &&
                        (hero.Completed.Contains(k) || CanRead && facts.Dead.Contains(k)))??"";
                    if(back.NewVictory!="") return;
                    string saved=atStart[0];
                    if(!bosses.Contains(saved) || Done(saved) || Conflicting(saved) || second && !RescueFights.Contains(saved)) return;
                    if(!Delayed(saved) && (nodes.ContainsKey(saved) || AvailableFight(saved))) target=saved;
                }
                if(target=="") target=second?SecondFight(FirstForRoute()):FirstFight();
                if(target=="" || second && nodes.TryGetValue("raid1",out var first) && first.OutingBoss=="") return;
                Place(target);
                back.OutingBoss=target;
                if(send!=null) send.OutingBoss=target;
                Require(back,target);
                if(send!=null) Require(nodes[target],dispatch);
            }
            Reserve("raid1","raidBoss",hero.FirstOuting);
            Reserve("raid2","return2",hero.SecondOuting);
            foreach(string key in new[]{"raid1","raid2"})
                if(nodes.TryGetValue(key,out var dispatch) && dispatch.OutingBoss=="") dispatch.Review=true;
        }

        void OrderOutings(Dictionary<string,Step> actions)
        {
            if(!actions.ContainsKey("raidBoss") && !actions.ContainsKey("return2")) return;
            // A first outing can still finish beyond the dungeon. A second
            // outing with no safe target is a check, not a gate on that route.
            if(ProtectRescue(actions))
            {
                foreach(string key in new[]{"kitchen","alva","dungeon"})
                    if(actions.TryGetValue(key,out var later)) Require(later,"return2");
            }
            if(actions.TryGetValue("raidBoss",out var check))
            {
                string first=check.OutingBoss!=""?check.OutingBoss:check.NewVictory;
                var stage=JourneyStage.MainPoints.FirstOrDefault(p=>p.Key==first);
                if(first=="tree") check.StageFire="游魂穴居地";
                // Keep a late catch-up on the first outing's reference band.
                // The full story still shows the earlier Irithyll rescue window.
                else if(stage!=null && EarlyFights.Contains(first)) check.StageFire=stage.Name;
                if(actions.TryGetValue("firstback",out var stock)) stock.StageFire=check.StageFire;
            }
            if(actions.TryGetValue("cuculus",out var summon))
                foreach(string key in new[]{"raid1","raid2"})
                    if(actions.TryGetValue(key,out var send) && send.OutingBoss=="oldking") Require(summon,key);
        }

        string FightName(string id)=>roads[id].Title.Split('，')[0].Replace("击败","");

        string OutingInstruction(Step step)
        {
            bool first=step.Key=="raid1" || step.Key=="raidBoss";
            bool sending=step.Key=="raid1" || step.Key=="raid2";
            string boss=step.OutingBoss==""?"":FightName(step.OutingBoss);
            if(sending)
            {
                if(boss=="") return "暂时别派小偷。先核对本轮还有没有能触发归来的首领。";
                string verify=step.Lap==First && player!=null && !CanRead?"先在游戏里确认"+boss+"还活着。":"";
                return verify+(first?"先留住"+boss+"。交还骨头、刷新祭祀场，等小偷出发去不死聚落后再打。":
                    "先留住"+boss+"。确认杰克巴尔多已出井、仍在冷冽谷厨房，再派小偷去冷冽谷。出发后再打这位首领。");
            }
            string after=first?"回祭祀场核对首次归来。":"回祭祀场铁匠旁找小偷，检查新货。若他遇难，去厨房外下水道查骨灰。";
            if(step.NewVictory!="") return "派出后新增了"+FightName(step.NewVictory)+"的击败记录，先别再打别的首领。"+after;
            if(boss!="") return "小偷出发"+(first?"":"并安排好救援")+"后，击败"+boss+"。若已打过其他首领，先核对归来。"+after;
            return "无法确认外出和击败首领的先后。若派出后打过首领，无需再打。"+after;
        }
    }
}
