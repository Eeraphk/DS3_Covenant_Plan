using System;
using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    // Build an itinerary from immutable detection results and user confirmations.
    // No game, backup or OS operations are needed for a replan.
    internal sealed partial class Planner
    {
        const int Bow=0x60000014, Twin=0x005fac30, YorshkaChime=0x00c88020, PorcineShield=0x01448df0;
        static readonly int[] Originals={0x005f8520,0x005fd340};
        readonly Itinerary map;
        readonly Dictionary<string,Road> roads;
        readonly Character player;
        readonly JourneyFacts facts;
        readonly Journal journal;
        readonly HeroPlan hero;
        readonly Dictionary<int,Entry> items;
        readonly HashSet<int> collected;
        readonly HashSet<string> passed=new HashSet<string>();
        readonly HashSet<string> bosses=new HashSet<string>();
        readonly Dictionary<string,string> block=new Dictionary<string,string>();
        readonly Dictionary<string,string> problem=new Dictionary<string,string>();
        readonly Dictionary<string,Step> nodes=new Dictionary<string,Step>();
        readonly Dictionary<int,int> used=new Dictionary<int,int>();
        readonly HashSet<int> needed=new HashSet<int>();
        readonly HashSet<int> originalsNeeded=new HashSet<int>();
        readonly HashSet<string> wanted=new HashSet<string>();
        readonly List<string> endings=new List<string>();
        public readonly List<Step> Steps=new List<Step>();
        public readonly List<Step> History=new List<Step>();
        public readonly int First;
        public int Total {get;private set;}
        public int Remaining {get;private set;}
        public int TrackedItems {get;}
        public int TrackedStories {get;}
        public bool EmptyTracking {get;}
        public bool FullCollection {get;}
        public bool IncludeExtras {get;}
        public int Seen=>collected.Count;
        public bool Conflict {get;private set;}
        public readonly JourneyStage Progress;
        public bool CanRead=>player!=null && player.HistoryReadable;
        public bool UnknownLap=>player!=null&&player.Journey==0&&hero.ManualLap==0;
        int lap;
        bool Current=>lap==First;
        bool protectedSirris, doingHeysel, marry, hostile, shelter;
        string pledgeAfter="";
        string final;

        public Planner(Itinerary itinerary,Journal account,HeroPlan state,Character character,List<Entry> comparison)
        {
            map=itinerary; roads=itinerary.Roads; player=character; facts=player?.Facts??new JourneyFacts();
            journal=account; hero=state; items=comparison.ToDictionary(e=>e.Item.Id);
            First=state.Number; lap=First;
            collected=new HashSet<int>(state.Seen.Concat(state.Manual).Where(items.ContainsKey));
            collected.UnionWith(comparison.Where(e=>e.Status==State.Held||e.Status==State.Former).Select(e=>e.Item.Id));
            // Keep saved preferences separate from what this goal can schedule.
            // An explicitly pinned story is itself a target, even without items.
            TrackedItems=state.Tracked.Distinct().Count(items.ContainsKey);
            TrackedStories=map.Quests.Count(q=>state.PinnedQuests.Contains(q.Id) || state.ExtraJourneys.Contains(q.Id));
            EmptyTracking=state.Goal==2 && TrackedItems==0 && TrackedStories==0;
            FullCollection=state.Goal==1;
            IncludeExtras=!FullCollection && !EmptyTracking && state.Extras;
            ShadeSelected=FullCollection && state.TryShade;
            needsShadePair=FullCollection && MissingShadePair();
            bosses.UnionWith(map.Trophies.Where(x=>x.Group=="首领").Select(x=>x.Id));
            bosses.UnionWith(new[]{"cinder","grave","friede","demon","spear","midir","gael"});
            ReadJourney();
            // Later evidence may close a window, never light a bonfire on the map.
            Progress=new JourneyStage(passed,CanRead?facts.Fires.AsEnumerable():Enumerable.Empty<string>());
            InferJourney();
            SetGoals();
            Calculate();
        }

        public int Count(Trophy t)=>t.Items.Count(collected.Contains);
        public bool Has(int id)=>collected.Contains(id);
        public bool Automatic(Trophy t)=>player?.Steam?.Unlocked.Contains(t.Id)==true;
        public bool Confirmed(Trophy t)=>Automatic(t)||journal.Unlocked.Contains(t.Id);
        public string Evidence(Trophy t)
        {
            if(t.Id=="all") return map.Trophies.Count(x=>x.Id!="all"&&Confirmed(x))+" / 42  已确认";
            if(t.Items.Length>0) return Count(t)+" / "+t.Items.Length+"  已收集";
            if(t.Id=="firemax" && facts.EstusLevel>=0) return "恢复量 +"+facts.EstusLevel;
            if(t.Id=="estus" && facts.FullFlasks) return "红蓝瓶共 15 次";
            if(Confirmed(t)) return "";
            if(t.Group=="结局") return hero.Completed.Contains(t.Rule)?"本轮手动完成":facts.Endings.Contains(t.Id)?"有结局记录，待确认":player?.Steam==null?"请对照 Steam":"";
            if(t.Group=="强化")
            {
                if(t.Id=="forge"&&facts.MaxWeapon) return "持有 +10 装备";
                if(t.Id=="infuse") return "已核对 "+UpgradeNodes(t).Count(n=>hero.Completed.Contains(n.Id))+" / 15";
                if(t.Id=="estus"&&CanRead) return "本轮拾取 "+facts.Picked.Count(k=>k.StartsWith("e"))+" / 11";
                return "请对照 Steam";
            }
            if(passed.Contains(t.Rule)) return Source(t.Rule);
            if(facts.Victories.Contains(t.Rule)) return "有历史击败记录";
            if(facts.Uncertain.Contains(t.Rule)) return "记录不一致";
            return player==null?"未检测":player.Steam==null?"待核对":"";
        }

        IEnumerable<Road> UpgradeNodes(Trophy t)
        {
            if(t.Id=="estus" || t.Id=="firemax")
                return JourneyFacts.Upgrades.Where(x=>x.key.StartsWith(t.Rule,StringComparison.Ordinal)).Select(x=>roads[x.key]);
            return roads.Values.Where(n=>t.Id=="forge"?n.Id=="forge":n.Id.StartsWith("inf",StringComparison.Ordinal));
        }
        bool Include(Item i)=>i.Dlc==0 || (hero.Dlc & i.Dlc)!=0;
        bool Held(int id)=>items[id].Status==State.Held;

        void SetGoals()
        {
            var scope=new HashSet<int>();
            if(hero.Goal==0)
            {
                foreach(var t in map.Trophies.Where(t=>!Confirmed(t)&&t.Id!="all"))
                {
                    if(t.Items.Length>0) scope.UnionWith(t.Items);
                    else if(t.Group=="结局")
                    {
                        if(!hero.Completed.Contains(t.Rule)) endings.Add(t.Rule);
                    }
                    else if(t.Group=="强化")
                    {
                        if(t.Id=="firemax"&&facts.EstusLevel>=10 || t.Id=="estus"&&facts.FullFlasks ||
                           t.Id=="forge"&&facts.MaxWeapon) continue;
                        if(player!=null && !player.KeysUncertain)
                        {
                            if(t.Id=="firemax" && facts.Quantity(0x4000085f)>0)
                            {
                                wanted.Add("burnBone");
                                if(facts.EstusLevel>=0 && facts.EstusLevel+facts.Quantity(0x4000085f)>=10) continue;
                            }
                            if(t.Id=="estus" && facts.Quantity(0x4000085d)>0)
                            {
                                wanted.Add("turnFlask");
                                if(facts.Quantity(0x4000085d)>=11 ||
                                   facts.Charges<15 && facts.Charges+facts.Quantity(0x4000085d)>=15) continue;
                            }
                        }
                        foreach(var n in UpgradeNodes(t)) wanted.Add(n.Id);
                    }
                    else if(!facts.Victories.Contains(t.Rule)) wanted.Add(t.Rule);
                }
            }
            else if(FullCollection)
            {
                scope.UnionWith(items.Values.Where(e=>Include(e.Item)).Select(e=>e.Item.Id));
            }
            else scope.UnionWith(hero.Tracked.Where(items.ContainsKey));
            Total=scope.Count;
            needed.UnionWith(scope.Where(id=>!collected.Contains(id)));
            Remaining=needed.Count;
            if(needed.Contains(Twin))
            {
                // A historical sighting cannot pay the cost of a transposition.
                foreach(int id in Originals.Where(id=>!Held(id)))
                { needed.Add(id); originalsNeeded.Add(id); }
            }
            if(!EmptyTracking && Itinerary.Finals.Contains(hero.Ending) && !hero.Completed.Any(Itinerary.Finals.Contains) &&
               (hero.Goal!=0 || endings.Contains(hero.Ending)))
            { endings.Remove(hero.Ending); endings.Insert(0,hero.Ending); }
            foreach(int id in scope.Where(collected.Contains))
            {
                var row=PickupStep(map.Drops[id],0);
                row.Done=true; row.Manual=hero.Manual.Contains(id); row.Reason=row.Manual?"手动确认收过":
                    Held(id)?"当前持有":items[id].Status==State.Former?"有获得记录":"此前检测时收过";
                History.Add(row);
            }
            foreach(var n in roads.Values.Where(x=>passed.Contains(x.Id)))
            {
                var row=NodeStep(n); row.Done=true; row.Manual=hero.Completed.Contains(n.Id);
                row.Reason=Source(n.Id);row.Inferred=Inferred(n.Id);row.Review=Conflicting(n.Id);
                if(row.Inferred) row.Action="本轮按必经条件规划，未写入游戏或手动记录。若推断有误，请核对依据。";
                row.Warning=row.Review?"证据不一致，先在游戏中核对。":"";
                History.Add(row);
            }
            foreach(string key in hero.Deferred)
            {
                Step row=null;
                if(roads.TryGetValue(key,out var n)) row=NodeStep(n);
                else if(key.StartsWith("i") && Int32.TryParse(key.Substring(1),System.Globalization.NumberStyles.HexNumber,
                    null,out int id) && map.Drops.ContainsKey(id)) row=PickupStep(map.Drops[id],0);
                if(row!=null) { row.Deferred=true; row.Manual=true; row.Reason="本轮已延后"; History.Add(row); }
            }
        }

        // A missed prerequisite may already have been finished in game. This
        // review list lets the player correct it without crediting its rewards.
        public IEnumerable<Step> Checkpoints()
        {
            foreach(var n in roads.Values.OrderBy(x=>x.Rank))
            {
                if(TrialNode(n.Id) && !ReserveShade) continue;
                var record=History.FirstOrDefault(r=>r.Item==null && r.Key==n.Id);
                if(record!=null) { yield return record;continue; }
                if(passed.Contains(n.Id)) continue;
                var step=NodeStep(n);
                step.Review=true;
                if(Deadline(n))
                {
                    step.Reason=WindowClosed(n)+"仅在此前确实做过时确认。";
                    step.Action=n.Id=="heysel"?"先核对动作栏是否已经习得「郑重道谢」。本轮已无法补召。":
                        "核对截止前是否完成「"+n.Title+"」，不要照着旧攻略重新执行。";
                }
                else step.Reason="仅核对本轮已做过的操作。";
                yield return step;
            }
        }
        bool Done(string id) => Current && passed.Contains(id);
        bool Delayed(string id)=>Current&&hero.Deferred.Contains(id);
        bool PastEnd=>Current&&(hero.Ending=="over" || hero.Completed.Any(Itinerary.Finals.Contains));
        bool Closed(string id)=>Done(id) || (id=="cinder" && PastEnd);
        bool Deadline(Road n)=>HardStops.Contains(n.Id) && Closed(n.Until);
        bool EndPossible(string id)
        {
            if(Delayed(id) || PastEnd) return false;
            if(id=="usurp" && (LondorHostile || Current && NeedsPeace)) return false;
            if(id=="usurp" && !Done("wedding"))
                return !Done("cinder")&&!Saving.Any(Done)&&!Done("paleInv")&&!Delayed("wedding") &&
                    (Done("pilgrim")||!Done("pontiff")) && (Done("yuria")||!Done("watchers")) &&
                    !Delayed("yoel") && !Delayed("yuria");
            return !(id=="link" && Current && facts.Sigils>=8);
        }

        void Why(string key,string reason,string marker="")
        {
            if(problem.ContainsKey(key)) return;
            problem[key]=reason;
            block[key]=marker;
        }

        bool Allow(string id)
        {
            if(Done(id)) return true;
            var n=roads[id];
            if(Delayed(id)) return false;
            if(id=="raid1" && !addingSide && FirstFight()=="") return false;
            if(Deadline(n)) return false;
            if((id=="londorBook" || id=="yuria") && (LondorHostile || Done("saveAnri"))) return false;
            if(id=="morion" && Saving.Any(HasNode)) return false;
            if(Saving.Contains(id) && HasNode("morion")) return false;
            if(TrialNode(id) && !Trial || id=="healSigil" && Current && ReserveShade) return false;
            if(Trial && (id=="paleInv" || id=="pale2" || id=="paleSet" || id=="pale" || id=="duel" || TrialNode(id)))
                return !addingSide || nodes.ContainsKey(id);
            if(ShadeLocked && (id=="paleInv" || id=="pale2") || Current && NeedsPeace && !Trial && Friendly.Contains(id)) return false;
            if(addingSide) return SideAllowed(id);
            if(Sirris.Contains(id) && (Done("tongue") ||
                doingHeysel && id!="bow" && id!="sirris")) return false;
            if((id=="heysel" || id=="tongue") && protectedSirris) return false;
            if(Saving.Contains(id) && AnriWedding) return false;
            if((id=="pilgrim"||id=="wedding") && (shelter||Saving.Any(HasNode))) return false;
            if((id=="paleInv" || id=="pale2" || id=="healSigil") && !hostile) return false;
            if((id=="pale" || id=="duel" || id=="morion" || id=="pilgrim" || id=="wedding") &&
               (hostile || LondorHostile)) return false;
            if(id=="yuria" && LondorHostile) return false;
            if(id=="usurp" && (final!="" && final!="usurp" || !EndPossible(id))) return false;
            if(id=="mound" && Done("tree")) return false;
            return true;
        }

        bool HasCatarinaSet=>map.Quests.Single(q=>q.Id=="Q07").Rewards
            .Count(id=>items[id].Item.Set=="卡塔利纳" && Held(id))==4;
        IEnumerable<string> Needs(Road node)
        {
            if(node.Id=="hawkShield" && (Done("grass") || Done("hawk"))) return Array.Empty<string>();
            if(node.Id=="morion" && OrbeckAshes) return new[]{"morionPact"};
            if(node.Id=="morionPact" && OrbeckAshes) return new[]{"yuria"};
            if(node.Id=="yuriaEnd" && Done("usurp")) return new[]{"usurp"};
            if(node.Id=="anriSet" && AnriWedding) return new[]{"wedding"};
            if(node.Id=="orb" && Current)
            {
                if(Carry(0x400007d1)) return new[]{"wall"};
                if(Carry(0x40000175) && (Done("tree") || CanRead && facts.Fires.Contains("悬崖下地下室")))
                    return new[]{"leon"};
            }
            if(node.Id=="quelanaBook" && Current && Carry(0x40000852)) return new[]{"karla"};
            if(node.Id=="graveBook" && Current && Carry(0x40000853)) return new[]{"karla"};
            if(node.Id=="well" && Current && HasCatarinaSet)
                return new[]{"chapel","onion"};
            if(Trial)
            {
                switch(node.Id)
                {
                    case "paleInv":return new[]{"keep","shadeStart1"};
                    case "pale":return new[]{"yuria","fires","shadePeace1"};
                    case "pale2":return new[]{"manor","paleInv","shadeStart2"};
                    case "paleSet":return new[]{"paleInv","pale2","shadePeace2"};
                    case "duel":return new[]{"manor","yuria",Active("paleSet") || HasNode("pale2")?"shadePeace2":"shadePeace1"};
                }
            }
            if(node.Id=="pale2" && Done("watchers") && !Done("paleInv") && LondorHostile)
                return new[]{"manor"};
            if(node.Id=="paleInv" && LondorHostile) return new[]{"keep"};
            if(node.Id=="heap" && (Done("friede")||nodes.ContainsKey("friede"))) return new[]{"friede"};
            if(IsOfferingVisit(node.Id))
            {
                if(protectedSirris && pledgeAfter!="") return node.Needs.Concat(new[]{pledgeAfter});
            }
            return node.Needs;
        }

        // Check the whole dependency chain before adding any step. A blocked
        // branch must not leak a destructive or mutually exclusive prerequisite.
        string Obstacle(string id)
        {
            if(Done(id) || addingSide && nodes.ContainsKey(id)) return "";
            if(!Allow(id)) return id;
            foreach(string parent in Needs(roads[id]))
            {
                var found=Obstacle(parent);
                if(found!="") return found;
            }
            return "";
        }

        void Explain(string key,string bad)
        {
            var node=roads[bad];
            if(Delayed(bad)) Why(key,"已将「"+node.Title+"」延至下轮。",bad);
            else if(bad=="raid1") Why(key,"本轮没有可确认的外出首领。先核对小偷是否已回来，没派出就留到下轮。",bad);
            else if(Deadline(node)) Why(key,WindowClosed(node)+"若此前已完成，可核对后重排。",bad);
            else if(TrialNode(bad) || bad=="healSigil" || bad=="paleInv" || bad=="pale2")
                Why(key,ShadeLocked?ShadeNote:"默认稳妥走法将白影敌对奖励与隆道尔友好路线分轮安排。");
            else if(new[]{"bow","sirris","silver","heysel","tongue","hodrick","oath","creighton"}.Contains(bad))
                Why(key,"贡献发青舌头会中断希里丝的任务，两条路线分轮完成。");
            else Why(key,"本轮已选择其他分支，或错过「"+node.Title+"」的时机。");
        }

        Step NodeStep(Road n,bool planned=false)
        {
            bool boss=bosses.Contains(n.Id);
            string warning=planned?"":n.Warning;
            var timing=TimingFor(n);
            bool check=Current && (Conflicting(n.Id) || Conflicting(n.Until) ||
                (player!=null && !CanRead && (boss || n.Until!="")));
            if(Current && player!=null && !CanRead && check) warning="本轮事件不可读，请在游戏中核对。"+warning;
            else if(check) warning="本轮首领记录不一致，先核对游戏内进度。"+warning;
            if(Current && KeyNeedsCheck(n.Id))
            { check=true; warning="贵重物品记录不完整，请先核对是否已取得或使用。"+warning; }
            if(n.Id=="healSigil" && Current && facts.Sigils>0)
                warning="本轮有 "+facts.Sigils+" 个黑暗印记。"+warning;
            if(n.Id=="burnBone" || n.Id=="turnFlask")
                warning="持有 "+facts.Quantity(n.Id=="burnBone"?0x4000085f:0x4000085d)+" 个，升级后重新检测。";
            if(Current && player!=null && !CanRead && n.Upgrade && n.Id.Length==3)
            { check=true; warning="本轮拾取记录不可用，请先核对。"+warning; }
            if(n.Id.StartsWith("inf") && facts.Infusions.Any(x=>n.Title.EndsWith(x)))
                warning="当前持有这种质变的装备，仍需确认是否亲手完成。"+warning;
            return new Step{Key=n.Id,Title=n.Title,Where=n.Fire,AlternateFire=n.AlternateFire,Zone=n.Zone,Action=n.Body,Warning=warning,
                Group=n.Upgrade?"强化":Itinerary.Finals.Contains(n.Id)?"结局":boss?"首领":n.Travel?"行进":"支线",
                StageFire=QuestTiming.Stage(n),Timing=timing,Order=n.Rank,Lap=lap,Transit=n.Travel,Review=check||VerifyWindow(n)};
        }
        Step PickupStep(Pickup drop,int order)
        {
            Item i=drop.Item;
            bool review=Current && items[i.Id].Status==State.Review;
            string warning=i.Kind=="戒指" && i.Caution.StartsWith("从第 ") && i.Caution.EndsWith("普通版与其他等级不能替代。") &&
                !UnknownLap?"":i.Caution;
            if(originalsNeeded.Contains(i.Id)&&collected.Contains(i.Id))
                warning="此前收过这件原料，但合成需要重新持有。"+warning;
            if(review) warning="存档中这项记录不完整，先核对是否已取得。"+warning;
            return new Step{Key=Step.For(i.Id),Item=i,Title=i.DisplayName,Where=i.Fire,Zone=i.Zone,Group=i.Kind,Order=order,Lap=lap,
                Action=i.Guide,Warning=warning,Review=review,Main=true};
        }

        void Add(Step step)
        {
            if(problem.TryGetValue(step.Key,out var cause))
            { step.Reason=cause; step.Blocker=block[step.Key]; }
            Steps.Add(step);
        }
        int Place(string id,bool primary=false)
        {
            if(Done(id)) return 0;
            if(nodes.TryGetValue(id,out var old))
            { old.Main|=primary; return old.Order; }
            Road n=roads[id];
            var row=NodeStep(n,true);
            row.Main=primary;
            row.Predecessors=Needs(n).Where(k=>!Done(k)).ToArray();
            foreach(string dep in row.Predecessors) row.Order=Math.Max(row.Order,Place(dep)+2);
            if(id=="leonSet" && nodes.TryGetValue("leonEnd",out var revenge))
                row.StageFire=revenge.StageFire;
            if(IsOfferingVisit(id))
                foreach(string k in row.Predecessors.Where(Sirris.Contains))
                    if(nodes[k].Order>n.Rank || k=="oath") row.StageFire=nodes[k].StageFire;
            nodes.Add(id,row);
            Add(row);
            return row.Order;
        }
        bool Goal(string id)
        {
            if(Done(id)) return true;
            string obstacle=Obstacle(id);
            if(obstacle!="") { Explain(id,obstacle); return false; }
            Place(id,true);return true;
        }

        // These purchases also have ordinary drops. Keep the drop route when the
        // player has not started the outings or the rescue window is uncertain.
        static string GreiratStock(string name)
        {
            switch(name)
            {
                case "教宗骑士曲剑":case "教宗骑士盾":return "firstback";
                case "贤者烛台":case "洛斯里克骑士剑":case "洛斯里克骑士大剑":
                case "骑士弩":case "洛斯里克骑士盾":case "洛斯里克骑士大盾":return "return2";
                default:return "";
            }
        }
        bool CanShop(string visit)
        {
            if(ThiefAshes) return false;
            if(HasNode(visit)) return true;
            if(!Current || visit!="return2" || !(addingSide || FullCollection)) return false;
            if(Done("raid2")) return !Delayed("return2");
            return (FullCollection || HasNode("cold")) && RescueOpen() &&
                SecondFight(FirstForRoute())!="" && Obstacle("return2")=="";
        }

        string[] Gates(Pickup d)
        {
            string stock=GreiratStock(d.Item.Name);
            if(stock!="" && CanShop(stock)) return new[]{stock};
            if(map.NestRewards.TryGetValue(d.Item.Id,out var trade)) return NestGates(trade);
            if((d.Item.Name=="致上谢意"||d.Item.Name=="猎杀骑士戒指") &&
                (Done("wolnir")||Delayed("tsorig")||Done("tsorigBody"))) return new[]{"tsorigBody"};
            if(d.Item.Name=="拟态") return new[]{AnriWedding?"wedding":"saveAnri"};
            if(d.Item.Name=="战前鞠躬" && !Done("pale") && (Done("watchers") || Delayed("pale") || Done("duel"))) return new[]{"duel"};
            if(d.Item.Name=="以剑立誓" && (Done("earlyGotthard") || !Done("gotthard") && !Done("watchers") && !Delayed("earlyGotthard"))) return new[]{"earlyGotthard"};
            if(d.Item.Name=="安里的直剑" && AnriWedding) return new[]{"wedding"};
            if(d.Item.Name=="累积者" && !Done("mound") && (Done("tree") || Delayed("mound"))) return new[]{"hodrick"};
            if(d.Item.Name=="暗月之剑"||d.Item.Name=="暗月光剑"||d.Item.Name=="暗月戒指")
                if(collected.Contains(Bow) || Held(0x20002710)) return new[]{"yorshka"};
            if(Trial && d.Item.Name=="傀儡钩爪") return new[]{"paleInv","shadePeace1"};
            if(d.Item.Name=="傀儡钩爪" && !Done("paleInv") && (Done("pale2") || (Done("watchers") && LondorHostile)))
                return new[]{"pale2"};
            if(d.Item.Name=="半叶大刀" && Done("awaken")) return new[]{"hagLoot"};
            if((d.Item.Id==0x007d6d60 || d.Item.Id==0x116694e0) && !Done("heyselInv") &&
                (Done("watchers") || Delayed("heyselInv") || Done("heyselGrub"))) return new[]{"heyselGrub"};
            if(d.Item.Name=="郑重道谢" && Done("heysel")) return new string[0];
            return d.Gates;
        }

        bool TryDrop(int id)
        {
            var d=map.Drops[id]; var i=d.Item;
            string key=Step.For(id);
            if(lap<i.Cycle)
            { Why(key,i.Journey+"才能在原位置取得。"); return false; }
            if(Current && (Done("saveAnri") || LondorHostile) && d.Gates.Contains("yuria"))
            { Why(key,"本轮尤莉雅可能已离开，先核对商店和已有物品。"); return false; }
            if(Delayed(key)) { Why(key,"已手动移至下一轮。"); return false; }
            if(id==YorshkaChime && (needed.Contains(0x20004f6a)||needed.Contains(0x4036cb58)))
            { Why(key,"先取得计划里的暗月奖励，保留本轮献约定之证的机会。"); return false; }
            if(id==PorcineShield && lap==1 && facts.EstusLevel<10)
            { Why(key,"先把本轮遗骨留给营火，下轮再用多余的遗骨交换。");return false; }
            if(id==PorcineShield && Current && NestMaterial(map.NestRewards[id],lap)==null && NextBone()==null)
            { Why(key,"本轮没有确认可用的遗骨。若已消耗完，下轮再换。");return false; }
            if(id==Twin && Originals.Any(needed.Contains)) { Why(key,"先备齐两件合成原料。"); return false; }
            string[] gates=Gates(d);
            if(id==Twin) gates=new[]{"ludleth"};
            int supply=0;
            if(d.Soul!=0)
            {
                int spent=used.TryGetValue(d.Soul,out int value)?value:0;
                int held=Current?facts.Quantity(d.Soul):0;
                string boss=gates[0];
                int allotment=held+(Done(boss)?0:1);
                if(spent>=allotment)
                {
                    Why(key,spent==0 && boss=="leonEnd"?"本轮复仇已有记录，先核对罗莎莉亚的灵魂。若刚取得请重新检测，已消耗则需下轮再取。":
                        spent==0?"本轮首领已击败，库存里没有可用的"+map.Catalog.ById[d.Soul].Name+"。":
                        "同一份"+map.Catalog.ById[d.Soul].Name+"只能炼成一次，本轮已有安排。");
                    return false;
                }
                supply=spent+1;
                gates=spent<held?new[]{"ludleth"}:new[]{"ludleth",boss};
            }
            int after=0;
            foreach(string g in gates)
            {
                string obstacle=Obstacle(g);
                if(obstacle!="") { Explain(key,obstacle); return false; }
                after=Math.Max(after,roads[g].Rank);
            }
            foreach(string g in gates) after=Math.Max(after,Place(g));
            if(d.Soul!=0) used[d.Soul]=supply;
            if(id==Twin)
            {
                after=Math.Max(after,Steps.Where(r=>r.Lap==lap && r.Item!=null && Originals.Contains(r.Item.Id))
                    .Select(r=>r.Order).DefaultIfEmpty().Max());
            }
            var step=PickupStep(d,after+1);
            // A stored soul only needs transposition. Do not link the reward
            // back to the encounter that originally supplied the soul.
            step.RewardGates=gates;
            step.Predecessors=gates.Where(k=>!Done(k)).ToArray();
            // Some loot (e.g. Cuculus) only appears AFTER the boss that
            // shuts the summon window. Keep the cutoff on the summon, not the loot.
            var timed=gates.Where(g=>g!="ludleth").Select(g=>roads[g]).Where(n=>n.Until!="" && !Closed(n.Until) && !gates.Contains(n.Until) && !Done(n.Id))
                .OrderBy(n=>roads[n.Until].Rank).FirstOrDefault();
            if(timed!=null)
            {
                step.Timing=TimingFor(timed);
            }
            if(gates.Length==1 && nodes.TryGetValue(gates[0],out var anchor) && anchor.Group=="支线" && anchor.Where==step.Where)
                step.StageFire=anchor.StageFire;
            string stock=GreiratStock(i.Name);
            if(stock!="" && gates.Contains(stock))
            {
                step.Where=step.Zone="传火祭祀场";
                step.StageFire=QuestTiming.Stage(roads[stock]);
                step.Action="葛雷瑞特第"+(stock=="firstback"?"一":"二")+"次归来后，向他购买「"+i.Name+"」。"+
                    "若没上架，也可去"+i.Fire+"刷取。";
            }
            if(i.Name=="安里的直剑" && gates.Contains("wedding"))
                step.Action="完成婚礼后，重新传送到暗月灵庙，在安里身旁检查遗物。";
            if(i.Name=="安里的直剑" && gates.Contains("anriSword"))
            {
                step.Where=step.Zone="传火祭祀场";
                step.StageFire=QuestTiming.Stage(roads["anriSword"]);
                step.Action="向王座上的鲁道斯领剑后，核对背包和仓库。";
            }
            if(id==Twin)
            {
                step.Action="两件原料都在手后回祭祀场找鲁道斯。合成会消耗两把原剑，先确认图鉴已经记下它们。";
                step.Predecessors=step.Predecessors.Concat(Originals.Where(original=>Steps.Any(s=>s.Lap==lap && s.Item?.Id==original))
                    .Select(Step.For)).ToArray();
            }
            if(d.Soul!=0 && gates.Length==1)
                step.Action="已有"+map.Catalog.ById[d.Soul].Name+"，交过冶炼炉即可找鲁道斯炼成。";
            if(i.Name=="累积者" && gates.Contains("hodrick")) step.Action="本轮已错过背笼人。在大树门外通过希里丝的召唤符协助她，战后核对徽记。";
            if(i.Name=="拟态") step.Action=gates[0]=="wedding"?"完成婚礼后刷新，在暗月灵庙检查巡礼者遗体。":"在教会救下安里后，拾取巡礼者掉落的拟态。";
            if(id==0x20004e5e && Done("armour"))
            {
                step.Where="猎龙铠甲";
                step.Action="从猎龙铠甲营火原路返回，左转进升降机房。由左侧开口走上阳台，落到下方屋顶，在右手边拾取。";
            }
            if(gates.Contains("heyselGrub"))
            {
                step.Where="罗莎莉亚的寝室";step.Zone=Itinerary.Area(step.Where);
                step.StageFire=QuestTiming.Stage(roads["heyselGrub"]);
            }
            if(UnknownLap && i.Cycle>1) step.Review=true;
            if(Current && d.Soul!=0 && (player?.KeysUncertain==true || facts.Uncertain.Contains(d.Gates[0])))
            { step.Review=true; step.Warning="先核对首领和灵魂库存。"+step.Warning; }
            if(!problem.ContainsKey(key) && lap>First && i.Cycle>First) step.Reason=i.Journey;
            Add(step);
            return true;
        }

        bool Active(string g)
        {
            if(Delayed(g)||Done(g)) return false;
            if(wanted.Contains(g)) return true;
            return needed.Any(id=>!Delayed(Step.For(id)) && map.Drops[id].Gates.Contains(g));
        }
        void SelectBranches(bool favorHeysel)
        {
            bool viaHodrick=(Done("tree") || Delayed("mound")) && !Done("mound") &&
                needed.Any(id=>items[id].Item.Name=="累积者" && !Delayed(Step.For(id)));
            bool bridge=Active("creighton") || Active("bridgeLoot") && !Done("creighton");
            bool needHodrick=Active("hodrickLoot") && !Done("hodrick");
            bool needOath=(Active("oath") || Active("sunlessSet")) && !Done("oath");
            bool wantsSirris=Active("silver") || needHodrick || needOath || bridge || viaHodrick;
            bool wantsHeysel=Active("heysel") && !Delayed("heyselInv") && !Delayed("tongue");
            if(Current) Conflict=wantsSirris&&wantsHeysel&&!Done("watchers")&&!Done("tongue");
            doingHeysel=wantsHeysel && !Done("watchers") &&
                (!wantsSirris || Done("tongue") || Current && favorHeysel);
            // Protect every reachable Sirris goal, including the bridge shared
            // with Creighton. A blocked later reward must not hide an earlier one.
            protectedSirris=wantsSirris && !doingHeysel && !Done("tongue") && !Done("oath");
            pledgeAfter="";
            if(protectedSirris)
                foreach(string next in new[]{"oath","hodrick","creighton","silver","bow"})
                    if((Active(next) || next=="creighton" && bridge || next=="hodrick" && (viaHodrick||needHodrick) || next=="oath" && needOath) &&
                        !Done(next) && Obstacle(next)=="") { pledgeAfter=next;break; }
            final="";
            marry=hostile=shelter=false;
            foreach(string choice in endings)
            {
                if(!EndPossible(choice)) { Why(choice,"本轮条件不允许，保留至下一次可完成的旅程。");continue; }
                if(Obstacle(choice)!="") { Explain(choice,Obstacle(choice));continue; }
                final=choice;break;
            }
            bool friendly=Active("morion") || Active("pale") || Active("yuriaEnd") || Done("pilgrim");
            marry=final=="usurp" || Done("wedding") || (final=="" && (Active("wedding") || Active("yuriaEnd"))
                   && EndPossible("usurp") && !Done("saveAnri"));
            if(marry && final=="" && Active("yuriaEnd") && (!Closed("cinder") || Done("yuriaSummon"))) final="usurp";
            shelter=!AnriWedding && (Active("anriSword")||Active("anriSet")||Active("saveAnri"));
            SelectShade();
            hostile=!marry && (!friendly || LondorHostile) &&
                (Active("paleInv") || Active("pale2") || Active("paleSet"));
        }

        public string BranchNote { get;private set; }="先完成希里丝的委托，再向罗莎莉亚贡献发青舌头。";

        // Compare complete primary routes with the same initial goals. A delayed
        // prerequisite can make a nominally available branch cost an extra lap.
        // Optional quests, cards and history are built once, after the choice.
        void Calculate()
        {
            var itemsAtStart=needed.ToArray();
            var goalsAtStart=wanted.ToArray();
            var finalsAtStart=endings.ToArray();
            PlanPrimary(false);
            if(Conflict)
            {
                var sirris=Steps.ToArray();
                Steps.Clear();problem.Clear();block.Clear();
                needed.Clear();needed.UnionWith(itemsAtStart);
                wanted.Clear();wanted.UnionWith(goalsAtStart);
                endings.Clear();endings.AddRange(finalsAtStart);
                PlanPrimary(true);
                int Last(IEnumerable<Step> route)=>route.Select(s=>s.Lap).DefaultIfEmpty(First).Max();
                int lastS=Last(sirris),lastH=Last(Steps);
                // Unresolved goals always lose. At equal finish time prefer to
                // obtain more targets earlier, then keep the usual Sirris order.
                var candidates=new[]{sirris,Steps.ToArray()};
                var best=candidates.OrderBy(route=>route.Count(s=>s.Reason=="路线前置待核对"))
                    .ThenBy(Last).ThenBy(route=>route.Where(s=>s.Main).Sum(s=>s.Lap-First)).First();
                bool automatic=hero.Priority!="heysel" && hero.Priority!="sirris";
                bool heysel=automatic?best!=sirris:hero.Priority=="heysel";
                if(!heysel) { Steps.Clear();Steps.AddRange(sirris); }
                int chosen=heysel?lastH:lastS,other=heysel?lastS:lastH;
                BranchNote=(automatic?"自动优先":"已指定优先")+(heysel?"海泽尔":"希里丝")+"。"+
                    (chosen>other?"按当前延后设置要多 "+(chosen-other)+" 轮，改选自动可缩短。":
                    chosen<other?"按当前进度可少用 "+(other-chosen)+" 轮。":"两种顺序所需周目相同。");
            }
            AddStories();
            RefreshQuestText();
            var sorted=Steps.OrderBy(x=>x.Lap).ThenBy(x=>x.Order).ThenBy(x=>x.Where)
                    .ThenByDescending(x=>x.Warning!="").ThenBy(x=>x.Key,StringComparer.Ordinal).ToList();
            Steps.Clear();Steps.AddRange(sorted);
            lap=First;
        }

        void PlanPrimary(bool favorHeysel)
        {
            // Each new lap creates one new opportunity per soul source. A bounded
            // pass also guards against a bad future ruleset creating an endless journey.
            for(lap=First;lap<First+12;lap++)
            {
                nodes.Clear();used.Clear();
                SelectBranches(favorHeysel);
                RestoreShadeChecks();
                if(final!="" && Goal(final)) endings.Remove(final);
                foreach(string id in wanted.OrderBy(k=>roads[k].Rank).ToArray())
                    if(Goal(id)) wanted.Remove(id);
                foreach(int id in needed.OrderBy(id=>id==Twin?2:items[id].Item.Achievement?0:1)
                    .ThenBy(id=>id).ToArray())
                    if(TryDrop(id)) needed.Remove(id);
                PlanOutings();
                if(NothingLeft()) break;
            }
            if(!NothingLeft())
            {
                // Unresolved rules are review items, never an invented future cycle.
                lap=First;
                foreach(string id in endings.Concat(wanted).Distinct())
                { var r=NodeStep(roads[id],true); r.Review=true;r.Reason="路线前置待核对";Steps.Add(r); }
                foreach(int id in needed)
                { var r=PickupStep(map.Drops[id],0);r.Review=true;r.Reason="路线前置待核对";Steps.Add(r); }
            }
        }
        bool NothingLeft()=>endings.Count==0&&needed.Count==0&&wanted.Count==0;
    }
}
