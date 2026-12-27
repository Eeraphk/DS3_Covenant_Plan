using System;
using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    internal sealed class QuestState
    {
        public Quest Story;
        public Road[] Chain,FullChain,Focus;
        public Road[] RequiredSteps=Array.Empty<Road>();
        // The workbook groups several independent rewards under a single NPC.
        // Name the part being played, without changing the full story or its ID.
        public string TitleFor(Road[] steps)
        {
            bool Has(string key)=>steps.Any(n=>n.Id==key);
            if(steps.Length==0) return Story.Title;
            switch(Story.Id)
            {
                case "Q04":
                    bool leon=Has("leon")||Has("orb")||Has("blackOrb")||Has("leonEnd")||Has("leonSet");
                    bool pledge=Has("pledge") || Has("pledge30");
                    if(!leon) return pledge?"罗莎莉亚誓约":"罗莎莉亚的寝室";
                    if(!pledge && (Has("blackOrb") || Has("leonEnd") || !Has("rosaria"))) return "李奥纳德";
                    break;
                case "Q01":if(steps.All(n=>n.Id=="yoel")) return "尤艾尔";break;
                case "Q09":if(!Has("morne")&&!Has("morneSet")) return "伊莉娜";break;
                case "Q10":if(!Has("cuculus")&&!Has("cage")) return "柯弭库斯";break;
                case "Q12":if(steps.All(n=>n.Id=="torso")) return "光辉龙体石";break;
                case "Q20":if(steps.All(n=>n.Id=="blackHand")) return "歌德希尔特遗物";break;
                case "Q25":if(!Has("friede")&&!Has("attic")&&!Has("friedeSet")) return "绘画世界探索";break;
                case "Q27":if(!Has("dunnel")) return "咒术送灵火";break;
                case "Q32":if(!Has("seeker")) return "黑魔女套装";break;
                case "Q33":if(!Has("ledo")) return "哈维尔戒指+3";break;
            }
            return Story.Title;
        }
        public Road Next;
        public int Missing;
        public bool Required, NextRequired, Tracked, Complete, Paid, Missed, Ready, Included, Queued;
        public readonly Dictionary<Road,string> ReviewNotes=new Dictionary<Road,string>();
        public bool Review=>ReviewNotes.Count>0;
        public readonly HashSet<Road> UrgentSteps=new HashSet<Road>();
        public Road Check;
        // FullChain is for browsing, Focus contains only actions actually assigned
        // to this route. A missing reward or a shared stop alone does not enroll a story.
        public bool ThisRound=>Included && Focus.Length>0 && !Complete && !Spare && !Settled;
        public bool NeedsCheck=>Review && (ThisRound || Check!=null && !Complete && !Spare && !Settled);
        public bool Urgent=>ThisRound && UrgentSteps.Count>0;
        public bool Active(Road n)=>ThisRound && Focus.Contains(n);
        public bool PendingCheck(Road n)=>n!=null && NeedsCheck && ReviewNotes.ContainsKey(n);
        public bool CanConfirm(Road n)=>PendingCheck(n) || n==Next && Active(n) && Ready;
        public bool AtRisk(Road n)=>Urgent && UrgentSteps.Contains(n);
        public string Cutoff="", Conflict="", Hint="";
        public bool Settled=>Paid && !Tracked && !Included && !Queued;
        // A manually appended replay can coexist with newly chosen goals here.
        public bool Spare=>Queued && !Included || !Complete && !Settled && (Missed || Conflict!="");
        public bool Interrupted;
        public string HoldGroup=>Queued?"已追加周目":Missed?"手动延后":Interrupted?"本轮已中断":"路线取舍";
        public bool Now=>ThisRound && (Ready || Review || Tracked);
        public string Status=>Complete?"已完成":Spare?HoldGroup:Settled?"奖励已齐":
            PendingCheck(Next)?"待核对":!ThisRound?"未排入本轮":NextRequired&&Ready?"当前必做":
            Urgent?"即将错过":Ready?"进行中":"暂未开放";
    }

    internal sealed partial class Planner
    {
        public readonly List<QuestState> Stories=new List<QuestState>();
        public int AddedLap {get;private set;}
        public bool Passed(string key)=>passed.Contains(key);
        bool addingSide;
        bool HasNode(string k)=>Done(k)||nodes.ContainsKey(k);
        static readonly string[] Sirris={"sirris","bow","silver","hodrick","oath","creighton"};
        static readonly string[] Hostile={"healSigil","paleInv","pale2","paleSet"};
        static readonly string[] Friendly={"pale","duel","morion","pilgrim","wedding","yuriaSummon","usurp","yuriaEnd"};
        static readonly string[] Saving={"saveAnri","assistAnri","anriSword","anriHollow"};
        bool AnriWedding=>marry || HasNode("wedding") || HasNode("pilgrim");

        // Optional work can depend on the locked route, never rewrite its choices.
        static bool IsOfferingVisit(string key)=>key=="pledge" || key=="pledge30" || key=="blackOrb" || key=="leonEnd";

        string Incompatible(string key)
        {
            if(Sirris.Contains(key) && (HasNode("tongue")||HasNode("heysel")||
                (HasNode("pledge")||HasNode("pledge30")||HasNode("blackOrb")||HasNode("leonEnd"))&&!HasNode("oath")))
                return Done("tongue")?Source("tongue")+" · 本轮已献舌。若有误，请在周目规划中核对对应操作。":
                    HasNode("heysel")?"本轮计划召唤海泽尔。若优先完成希里丝支线，请暂缓向罗莎莉亚贡献发青舌头，改在其他周目召唤海泽尔。":
                    "想保留希里丝支线，请先完成她的委托，再向罗莎莉亚贡献发青舌头。";
            if((key=="tongue" || key=="heysel" || IsOfferingVisit(key)) &&
                Sirris.Any(k=>k!="sirris" && k!="bow" && HasNode(k)) && !Done("oath"))
                return "本轮优先希里丝。完成她的支线前，请勿向罗莎莉亚贡献发青舌头。";
            if(Trial && (TrialNode(key) || key=="pale" || key=="duel" || key=="paleInv" || key=="pale2" || key=="paleSet"))
                return "";
            if(Trial && (key=="saveAnri" || key=="pilgrim" || key=="morion" || key=="wedding" || key=="yuriaSummon" || key=="yuriaEnd"))
                return "进阶走法不和尤莉雅、安里相关取舍同时安排。";
            if((key=="paleShop" || Hostile.Contains(key)) && (Friendly.Any(HasNode) || (Current && facts.Sigils>=8 && player?.KeysUncertain!=true)))
                return "本轮保留隆道尔友好线。治愈印记会中断婚礼或友好奖励。";
            if(Friendly.Contains(key) && Hostile.Any(HasNode))
                return "本轮走白影敌对线，无法同时保留隆道尔友好线。";
            if(Saving.Contains(key) && HasNode("morion") || key=="morion" && Saving.Any(HasNode))
                return "击倒教会的巡礼者会让尤莉雅离开，无法再向她交付欧贝克的骨灰。";
            if(key=="londorBook" && !Done(key) && (LondorHostile || Done("saveAnri")))
                return "尤莉雅可能已离开。先核对圣典是否已经交付，再决定是否延后。";
            if(Saving.Contains(key) && (HasNode("wedding")||HasNode("pilgrim")) ||
               (key=="wedding" || key=="pilgrim") && Saving.Any(HasNode))
                return "救下安里与保留巡礼者举行婚礼只能选一条。";
            if((key=="wedding"||key=="pilgrim") && (HasNode("link")||HasNode("end")))
                return "保留本轮已选结局，不自动安排婚礼。";
            if(Itinerary.Finals.Contains(key) && !HasNode(key) && (Current || Itinerary.Finals.Any(HasNode)))
                return "这条路线需要另选结局，当前结局保持不变。";
            return "";
        }

        bool SideAllowed(string id)=>Incompatible(id)=="" && !(id=="mound" && Done("tree")) &&
            !(id=="yuria" && LondorHostile) && (!Itinerary.Finals.Contains(id)||EndPossible(id));

        bool InRange(Quest q)=>q.Edition=="游戏本体" || (hero.Dlc&(q.Edition=="绘画世界"?1:2))!=0;
        string[] PathFor(Quest q)
        {
            switch(q.Id)
            {
                case "Q02":
                    if(AnriWedding)
                        return q.Chain.TakeWhile(k=>k!="saveAnri").Concat(new[]{"pilgrim","wedding","anriSet"}).ToArray();
                    break;
                case "Q04":
                    if(HasNode("pledge30")) return new[]{"leon","orb","rosaria","pledge","pledge30","blackOrb","leonEnd","leonSet"};
                    break;
                case "Q08": if(HasNode("morion")) return new[]{"orbeck","morionPact","scroll","seller","jailer","scholar","morion","coat"};break;
                case "Q13": if((Done("tree")||Delayed("mound"))&&!Done("mound")) return new[]{"sirris","bow","silver","hodrick"};break;
                case "Q14":
                    if(HasNode("heyselGrub") || (Done("watchers") || Delayed("heyselInv")) &&
                        !Done("heyselInv") && (hero.PinnedQuests.Contains(q.Id) || Has(0x60000010)) &&
                        (!Has(0x007d6d60) || !Has(0x116694e0))) return new[]{"heyselGrub"};
                    break;
                case "Q15":
                    if(Trial || TrialStarted) return TrialPath();
                    if(!LondorHostile && (HasNode("pale") || HasNode("duel") ||
                       !Has(0x60000012) && !Hostile.Any(HasNode) && !hero.ExtraJourneys.Contains(q.Id) &&
                       !Steps.Any(x=>x.Lap>First && !x.Optional && Hostile.Contains(x.Blocker))))
                        return new[]{"yoel","yuria",!Done("pale") && (Done("watchers")||Delayed("pale")||HasNode("duel"))?"duel":"pale"};
                    if(Done("pale2") && Done("paleInv")) return new[]{"pale2","paleSet"};
                    if(Done("pale2")) return new[]{"paleInv","pale2","paleSet"};
                    if(Done("paleInv")) return new[]{"paleInv","pale2","paleSet"};
                    if(Done("healSigil")) return q.Chain.SkipWhile(k=>k!="healSigil").ToArray();
                    break;
                case "Q20": if(!Done("earlyGotthard") && (Done("watchers")||Delayed("earlyGotthard")||HasNode("gotthard")))
                    return new[]{"gotthard","blackHand"};break;
                case "Q19": if(!Done("tsorig") && (Done("wolnir")||Delayed("tsorig"))) return q.Chain.Skip(1).ToArray();break;
            }
            return q.Chain;
        }

        // Use a separate pass over the baseline. Its item allocations, prerequisites
        // and lap assignments are already fixed. Do not start another solver loop.
        void AddStories()
        {
            lap=First; addingSide=true;
            nodes.Clear();used.Clear();problem.Clear();block.Clear();
            protectedSirris=false;
            var reserved=new HashSet<int>();
            var primary=new HashSet<string>();
            foreach(var s in Steps)
            {
                if(s.Item!=null) reserved.Add(s.Item.Id);
                if(s.Lap!=First) continue;
                primary.Add(s.Key);
                if(s.Item==null) nodes[s.Key]=s;
                else
                {
                    int soul=map.Drops[s.Item.Id].Soul;
                    if(soul!=0) used[soul]=(used.TryGetValue(soul,out int n)?n:0)+1;
                }
            }
            marry=HasNode("wedding")||HasNode("pilgrim");
            protectedSirris=nodes.ContainsKey("oath") && !Done("tongue");
            pledgeAfter=protectedSirris?"oath":"";
            int baseline=Steps.Count;
            AddedLap=Steps.Select(s=>s.Lap).DefaultIfEmpty(First).Max()+1;
            var candidates=map.Quests.OrderByDescending(q=>hero.PinnedQuests.Contains(q.Id))
                .ThenByDescending(q=>q.Id=="Q15" || q.Id=="Q14").ThenBy(q=>q.Id).ToList();
            foreach(var q in candidates)
            {
                // Tracked story steps take priority over incidental reward pickups.
                bool tracked=hero.PinnedQuests.Contains(q.Id);
                if(hero.ExtraJourneys.Contains(q.Id)) continue;
                // Finding the last missing item elsewhere must not strand an active outing.
                if(q.Id=="Q06" && (FullCollection || IncludeExtras || tracked))
                {
                    if(Done("raid2") && !Done("return2") && !Delayed("return2")) Place("return2",true);
                    if(Done("raid1") && !Done("firstback") && !Delayed("firstback") && !Delayed("raidBoss"))
                        Place("firstback",true);
                }
                if(!tracked && (!IncludeExtras || !InRange(q))) continue;
                if(tracked && !InsertChain(q)) continue;
                foreach(int id in q.Rewards.OrderByDescending(x=>items[x].Item.Achievement).ThenBy(x=>x))
                {
                    if(Has(id)||reserved.Contains(id)||!Include(items[id].Item)&&!tracked ||
                       items[id].Status==State.Review) continue;
                    var d=map.Drops[id];
                    // A shop alternative should never insert a separate farming
                    // detour (e.g. opening the Archives) into an optional story.
                    string visit=GreiratStock(d.Item.Name);
                    if(visit!="" && !CanShop(visit)) continue;
                    // Never spend a soul needed in a later primary journey.
                    if(d.Soul!=0 && Steps.Any(s=>s.Item!=null && map.Drops[s.Item.Id].Soul==d.Soul)) continue;
                    if(TryDrop(id)) reserved.Add(id);
                }
            }
            PlanOutings();
            foreach(var step in Steps.Skip(baseline)) step.Optional=true;
            ReviewShop();
            if(Passed("paleShop")) primary.Remove("paleShop");
            foreach(var number in Steps.Select(x=>x.Lap).Distinct()) BindTiming(number);
            foreach(var n in roads.Values)
                previewNeeds[n.Id]=Needs(n).Where(k=>!Passed(k)).ToArray();
            var current=new HashSet<string>(Steps.Where(s=>s.Lap==First).Select(s=>s.Key));
            foreach(var q in map.Quests) Stories.Add(Describe(q,primary,current));
            if(hero.ExtraJourneys.Count!=0)
            {
                lap=AddedLap;nodes.Clear();used.Clear();problem.Clear();block.Clear();
                marry=protectedSirris=false;pledgeAfter="";
                int before=Steps.Count;
                foreach(var q in map.Quests.Where(q=>hero.ExtraJourneys.Contains(q.Id)))
                {
                    if(!InsertChain(q)) continue;
                    foreach(int id in q.Rewards.OrderBy(i=>i))
                        if(!Has(id)&&!reserved.Contains(id)&&TryDrop(id)) reserved.Add(id);
                    Stories.Single(s=>s.Story==q).Queued=true;
                }
                PlanOutings();
                foreach(var step in Steps.Skip(before)) step.Optional=true;
                BindTiming(AddedLap);
            }
            addingSide=false;lap=First;
        }

        bool InsertChain(Quest q)
        {
            var path=PathFor(q);
            if(q.Id=="Q01" && Done("usurp")) path=new[]{"yuriaEnd"};
            if(path.Any(k=>Obstacle(k)!="")) return false;
            foreach(string key in path) Place(key,true);
            return true;
        }

        QuestState Describe(Quest q,HashSet<string> primary,HashSet<string> current)
        {
            var chain=PathFor(q).Select(k=>roads[k]).ToArray();
            bool lateGear=q.Id=="Q14" && chain.Any(n=>n.Id=="heyselGrub");
            bool checkGesture=lateGear && Deadline(roads["heysel"]) && !Done("heysel") &&
                !Delayed("heysel") && Steps.Any(s=>s.Lap>First && !s.Optional && s.Blocker=="heysel");
            if(checkGesture) chain=q.Chain.Select(k=>roads[k]).Concat(chain).ToArray();
            var state=new QuestState{Story=q,Chain=chain,Tracked=hero.PinnedQuests.Contains(q.Id),
                Missing=q.Rewards.Count(i=>!Has(i))};
            // Planning may skip setup after an encounter. The timeline keeps that branch's
            // original order without treating an unverified prerequisite as completed.
            state.FullChain=lateGear && !checkGesture
                ?q.Chain.Select(k=>roads[k]).Concat(chain).ToArray()
                :(q.Id=="Q15" && !Trial && !TrialStarted || q.Id=="Q19") && q.Chain.Last()==chain.Last().Id
                ?q.Chain.Select(k=>roads[k]).ToArray():chain;
            state.Paid=q.Rewards.Count>0 && state.Missing==0;
            // Require an action specific to this chain. Several other stories
            // share early dialogue, an equipment hand-in or a bridge encounter.
            // One checklist owner per shared action. FullChain still shows the
            // entire narrative when browsing either character.
            bool shadeSetup=current.Contains("pale") || current.Contains("duel") || current.Contains("shadeStart1") ||
                current.Contains("healSigil") || current.Contains("paleShop");
            bool shadeOwnsSetup=shadeSetup && (primary.Contains("pale") || primary.Contains("duel") || primary.Contains("shadeStart1") ||
                primary.Contains("healSigil") || !primary.Contains("yoel") && !primary.Contains("yuria"));
            bool SharedElsewhere(Road n)
            {
                switch(q.Id)
                {
                    case "Q01":return shadeOwnsSetup && (n.Id=="yoel" || n.Id=="yuria");
                    case "Q02":return n.Id=="pilgrim" || n.Id=="wedding";
                    case "Q07":return n.Id=="well";
                    case "Q13":return n.Id!="mound";
                    case "Q15":return !shadeOwnsSetup && (n.Id=="yoel" || n.Id=="yuria");
                    case "Q16":return n.Id=="silver";
                    default:return false;
                }
            }
            bool Own(Road n)
            {
                if(n.Travel || bosses.Contains(n.Id) || SharedElsewhere(n)) return false;
                if(q.Id=="Q15") return n.Id!="yoel" && n.Id!="yuria";
                return q.Id!="Q22" || n.Id=="exchange";
            }
            var pending=chain.Where(n=>!Done(n.Id)).ToArray();
            var scheduled=pending.Where(n=>current.Contains(n.Id)).OrderBy(n=>Scheduled(n).Order).ToArray();
            // An explicit goal such as joining Rosaria can itself be a travel stop.
            // A soul transposition alone never adds the remaining story of its boss.
            bool DirectStop(Road n,HashSet<string> keys)=>n.Travel && Steps.Any(x=>x.Lap==First &&
                x.Item!=null && keys.Contains(x.Key) && q.Rewards.Contains(x.Item.Id) && x.RewardGates.Contains(n.Id));
            bool Related(HashSet<string> keys)=>scheduled.Any(n=>keys.Contains(n.Id) && (Own(n) || DirectStop(n,keys)));
            // Heysel and Kirk also visit this room, independently of taking
            // Leonhard's key. Don't combine two separate goals into a longer quest.
            bool Belongs(Road n,HashSet<string> keys)=>keys.Contains(n.Id) &&
                !SharedElsewhere(n) &&
                (q.Id!="Q04" || n.Id!="rosaria" ||
                keys.Any(IsOfferingVisit) || DirectStop(n,keys));
            state.Required=Related(primary);
            state.Included=Related(current) || state.Tracked && scheduled.Length>0 && scheduled.Length==pending.Length;
            state.Focus=state.Included?scheduled.Where(n=>Belongs(n,current) ||
                state.Tracked && q.Id=="Q04" && n.Id=="rosaria").ToArray():Array.Empty<Road>();
            if(state.Focus.Length==0) state.Included=state.Required=false;
            if(state.Required) state.RequiredSteps=state.Focus.Where(n=>Belongs(n,primary)).ToArray();
            state.Complete=pending.Length==0;
            if(state.Complete) return state;
            // A missed hard gate can move a goal into a later journey. Preserve
            // its one useful verification without advertising the rest as urgent.
            if(checkGesture) state.Check=roads["heysel"];
            else
                state.Check=pending.FirstOrDefault(n=>Own(n) && !Delayed(n.Id) && Deadline(n) && (state.Tracked && !state.Included ||
                    Steps.Any(step=>step.Lap>First && !step.Optional && step.Blocker==n.Id)));
            var todo=state.Included?state.Focus:state.Check!=null?new[]{state.Check}:pending;
            state.Next=state.RequiredSteps.FirstOrDefault()??todo.First();
            state.NextRequired=state.RequiredSteps.Contains(state.Next);
            var gate=todo.Select(n=>Limit(state,n)).Where(l=>l.Kind==LimitKind.Hard || l.Kind==LimitKind.Suggested)
                .OrderBy(l=>roads[l.Event].Rank).FirstOrDefault();
            state.Cutoff=gate?.Event??"";
            state.Missed=todo.Any(n=>Delayed(n.Id));
            // A later uncertain encounter must not turn an earlier, unrelated
            // step into a "confirm you already did this" prompt.
            foreach(var n in state.Check==null?todo:todo.Union(new[]{state.Check}))
            {
                if(Deadline(n)) state.ReviewNotes[n]=WindowClosed(n)+(n.Id=="heysel"?"先查动作栏，确实未学会才在下轮召唤。":"若此前完成过，请核对。");
                else if(KeyNeedsCheck(n.Id)) state.ReviewNotes[n]="贵重物品记录不完整，先查背包和已交付或使用的进度。";
                else if(VerifyWindow(n)) state.ReviewNotes[n]=WindowMessage(n);
                else if((n.Id=="raid1" || n.Id=="raid2") && Scheduled(n)?.OutingBoss=="")
                    state.ReviewNotes[n]="没有确认可用的首领或救援条件，先别派出。只核对此前是否已经派出过。";
                else if(player?.KeysUncertain==true && q.Id=="Q15" && (n.Id=="paleShop" || n.Id=="yuria"))
                    state.ReviewNotes[n]="黑暗印记记录不确定，先核对尤莉雅是否已到祭祀场。";
                else if(Conflicting(n.Id) || Conflicting(n.Until) ||
                    Conflicting(Limit(state,n).Event) || player!=null && !CanRead && Limit(state,n).Kind!=LimitKind.None)
                    state.ReviewNotes[n]="当前证据不足，请先核对本轮进度。";
            }
            if(state.Missed) state.Hint="本轮已手动延后，可撤销。";
            else if(state.ReviewNotes.TryGetValue(state.Next,out var note)) state.Hint=note;
            state.Conflict=todo.Select(n=>Incompatible(n.Id)).FirstOrDefault(m=>m!="")??"";
            // Confirming a historical action is not an instruction to take the
            // conflicting branch. Only the actual missed gate may be confirmed.
            if(state.Check!=null || todo.All(n=>current.Contains(n.Id))) state.Conflict="";
            if(!state.Required && !state.Tracked && !state.Included && q.Rewards.Count==0) state.Conflict="";
            // A scheduled offering is a choice, not proof of lost access.
            state.Interrupted=q.Id=="Q03" && state.Conflict!="" && Done("tongue") && !Done("oath");
            // Only actual access or a reachable section can make a deadline urgent.
            bool Accessible(string key)
            {
                if(Done(key)) return true;
                var n=roads[key];
                if(bosses.Contains(key)) return false;
                return Pending(n).All(Accessible);
            }
            // A reachable area cannot stand in for an unconfirmed action in
            // another story. Keep urgency independent of manual confirmations.
            bool Waiting(string key)=>!Accessible(key) || !Done(key) && current.Contains(key) &&
                (key=="bow" || key=="tongue" || key=="silver" || key=="londorBook" ||
                 TrialNode(key) || Trial && (key=="paleInv" || key=="pale2") ||
                 key=="eyesPickup" || key=="eyes" || key=="blackOrb" || key=="raid1" || key=="raid2" || key=="return2" ||
                 key=="meet" || key=="yuria" || key=="well" || key=="patches");
            state.Ready=state.Included && !Pending(state.Next).Any(Waiting);
            if(state.ThisRound && !state.Ready && !state.PendingCheck(state.Next))
                state.Hint="前置："+string.Join("、",Pending(state.Next).Where(Waiting).Select(k=>roads[k].Title));
            // A shop check can precede a lockout without being a lockout itself.
            // Follow real prerequisites, never the index of the card in a story.
            void MarkUrgent(Road n)
            {
                if(!state.Active(n) || state.PendingCheck(n) || !state.UrgentSteps.Add(n)) return;
                foreach(string parent in Pending(n)) MarkUrgent(roads[parent]);
            }
            if(state.ThisRound)
                foreach(var n in state.Focus)
                {
                    var limit=Limit(state,n);
                    // A reminder before a boss must not make that boss appear
                    // inaccessible and hide the very reminder it protects.
                    if(limit.Kind==LimitKind.Hard && roads[limit.Event].Needs.All(Accessible)) MarkUrgent(n);
                }
            return state;
        }
    }
}
