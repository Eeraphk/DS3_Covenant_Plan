using System;
using System.Linq;
using System.Collections.Generic;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        // Construct a new planner after every change, just like the desktop.
        // No profile, inventory or backup is opened by these scenarios.
        static void ReplanTests(Itinerary book)
        {
            var db=book.Catalog;
            int Id(string name)=>db.Items.Single(i=>i.Name==name).Id;
            Character Fresh()=>new Character{Journey=3,HistoryReadable=true};
            HeroPlan Targets(params string[] names)=>new HeroPlan{Goal=2,Lap=3,Dlc=3,Tracked=names.Select(Id).ToList()};
            var c=Fresh();
            Planner Run(HeroPlan h)=>new Planner(book,new Journal(),h,c,db.Compare(c));
            Step Reward(Planner p,string name)=>p.Steps.Single(s=>s.Item?.Name==name);
            Step Record(Planner p,string id)=>p.History.Single(s=>s.Key==id && s.Done);
            bool Now(Planner p,string id)=>p.Steps.Any(s=>s.Key==id && s.Lap==3);
            int At(Planner p,string key)=>p.Steps.FindIndex(s=>s.Key==key && s.Lap==3);
            foreach(string later in new[]{"aldrich","cat","pontiff","yhorm","silver","archive","leonEnd","end","link","usurp","cinder"})
            {
                var h=Targets("郑重道谢");h.Completed.Add(later);
                var result=Run(h);
                Check(Reward(result,"郑重道谢").Lap==4 && !Now(result,"heyselInv") && !Now(result,"heysel") &&
                    Record(result,"watchers").Reason.Contains("推断") && !Record(result,"watchers").Manual &&
                    !h.Completed.Contains("watchers") && !c.Facts.Dead.Contains("watchers"),"inferred window "+later);
                h.Completed.Clear();
                Check(Reward(Run(h),"郑重道谢").Lap==3,"undo reopens "+later);
            }
            foreach(string possible in new[]{"dancer","armour","barracks","graves","champion","eyes","friede","heap","demon","deacons"})
            {
                var h=Targets("郑重道谢");h.Completed.Add(possible);
                Check(Now(Run(h),"heysel"),"route recommendation is not evidence "+possible);
            }
            var verify=Targets("郑重道谢");
            verify.Completed.Add("leonEnd");
            c.WatchersDefeated=false;
            var conflict=Run(verify);
            Check(conflict.Conflicting("watchers") && Record(conflict,"watchers").Review &&
                conflict.Stories.Single(q=>q.Story.Id=="Q14").Hint.Contains("不一致") && !Now(conflict,"heysel"),
                "contradictory boss evidence asks for review");
            Check(!conflict.Progress.Points("游戏本体",3).Any(point=>conflict.Progress.Known(point)!=null),
                "no inferred landmark appears as a map observation");
            c=Fresh();verify.Completed.Clear();
            verify.Ending="over";
            Check(Reward(Run(verify),"郑重道谢").Lap==4,"explicit finished journey closes the window");
            verify.Ending="";
            c.Facts.Fires.Add("大书库");
            Check(!Run(verify).Passed("watchers") && !Run(verify).Passed("archive"),"Archives fire alone is outside the gate");
            c.Facts.Fires.Add("罪业之都");
            Check(Run(verify).Passed("watchers") && !Run(verify).Passed("pontiff"),"capital bypasses Pontiff only");
            c.HistoryReadable=false;
            Check(!Run(verify).Passed("watchers"),"ignored unverified fires");
            c=Fresh();
            var gift=Targets("幻肢戒指","郑重道谢");
            gift.Completed.Add("pledge");
            var inferred=Run(gift);
            Check(Record(inferred,"pledge").Manual && new[]{"tongue","rosaria","chapel"}.All(k=>
                Record(inferred,k).Reason.Contains("推断") && !Record(inferred,k).Manual),"derived access is labelled separately");
            gift.Completed.AddRange(new[]{"heyselInv","heysel","tongue","rosaria"});
            var audit=Run(gift);
            foreach(string name in new[]{"幻肢戒指","郑重道谢"})
            {
                var r=Reward(audit,name);
                Check(r.Action.Contains("核对") && !r.Action.Contains("10 条") && !r.Warning.Contains("希里丝"),
                    "confirmation cannot repeat the action "+name);
            }
            gift.Completed.Clear();
            gift.Manual.Add(Id("幻肢戒指"));
            gift.Tracked.Add(Id("银猫戒指"));
            Check(!Run(gift).Passed("tongue") && Now(Run(gift),"silver"),"recording a reward gives no donation credit");
            gift.Manual.Clear();
            c.Facts.Victories.Add("watchers");c.Facts.Endings.Add("end");
            c.Facts.Goods[0x400002d8]=1;
            Check(!Run(gift).Passed("watchers") && !Run(gift).Passed("tongue"),"past victories, endings and carried souls are not current actions");
            c=Fresh();

            var tiers=Targets("幻肢戒指","蛆人杖","郑重道谢");
            var bothTiers=Run(tiers);
            Check(At(bothTiers,"tongue")<At(bothTiers,"heysel") && At(bothTiers,"heysel")<At(bothTiers,"pledge") &&
                At(bothTiers,"pledge")<At(bothTiers,"pledge30") && bothTiers.Purpose(book.Roads["pledge"])=="幻肢戒指" &&
                bothTiers.Purpose(book.Roads["pledge30"])=="蛆人杖","summon takes priority over cumulative thresholds");
            tiers.Completed.Add("pledge");
            var second=Run(tiers);
            Check(Now(second,"pledge30") && !Now(second,"pledge") && !Now(second,"tongue") &&
                second.ActionText(book.Roads["pledge30"]).Contains("30 条") && !Reward(second,"幻肢戒指").Action.Contains("献"),
                "ten does not prove thirty");
            tiers.Completed.Add("pledge30");
            Check(!Now(Run(tiers),"pledge30") && Reward(Run(tiers),"蛆人杖").Action.Contains("仓库"),
                "second tier confirmed but staff still unverified");
            var primaryRing=Targets("幻肢戒指");primaryRing.Extras=true;
            Check(!Run(primaryRing).ActionText(book.Roads["pledge"]).Contains("30 条"),
                "optional staff never changes primary ring instructions");
            foreach(string name in new[]{"幻肢戒指","蛆人杖","阳光滋润","郑重道谢"})
            {
                var h=Targets(name);
                var main=Run(h);h.Extras=true;var plus=Run(h);
                var compulsory=plus.Steps.Where(s=>!s.Optional).ToDictionary(s=>s.Key);
                var optionalKeys=new HashSet<string>(plus.Steps.Where(s=>s.Optional).Select(s=>s.Key));
                foreach(var n in main.Stories.SelectMany(q=>q.RequiredSteps))
                {
                    var step=compulsory[n.Id];
                    if(step.Predecessors.Any(k=>optionalKeys.Contains(k) && new[]{"tongue","pledge","pledge30"}.Contains(k)) ||
                       main.ActionText(n)!=step.Action || main.ImmediateRisk(n)!=plus.ImmediateRisk(n))
                        throw new Exception("Optional quest rewrote "+name+" / "+n.Id+" / "+string.Join(",",step.Predecessors)+" / "+step.Action);
                }
                Check(true,"optional goals do not change donation advice for "+name);
            }

            var both=Targets("银猫戒指","郑重道谢");
            var possibleDelays=new[]{"银猫戒指","郑重道谢"}.SelectMany(name=>Run(Targets(name)).Steps)
                .Where(s=>s.Item==null).Select(s=>s.Key).Distinct().ToList();
            foreach(var delay in possibleDelays)
            {
                both.Deferred.Clear();both.Deferred.Add(delay);
                Planner Pick(string priority) { both.Priority=priority;return Run(both); }
                int Last(Planner p)=>p.Steps.Where(s=>s.Item!=null && !s.Optional).Max(s=>s.Lap);
                var a=Pick("sirris");var b=Pick("heysel");var auto=Pick("");
                Check(Last(auto)<=Math.Min(Last(a),Last(b)) && auto.Steps.Count(s=>s.Item!=null)==2,
                    "compare feasible primary plans after deferring "+delay);
                if(delay=="sirris")
                    Check(Now(auto,"heysel") && Last(auto)==4 && !Now(a,"heysel") && Last(a)==5 &&
                        !auto.Steps.Any(s=>s.Lap==3 && s.Key=="silver"),"automatic vs explicit branch order");
            }
            Check(possibleDelays.Count>=27,"both complete prerequisite trees tested");
            both.Deferred.Clear();
            Check(Now(Run(both),"silver"),"undo removes the extra journey");
            foreach(string goal in new[]{"月牙曲剑","银面具","李奥纳德外衣","李奥纳德臂甲","李奥纳德长裤","阳光滋润"})
            {
                var p=Run(Targets(goal));
                Check(At(p,"capital")>=0 && At(p,"blackOrb")>At(p,"capital") && !Now(p,"yhorm") &&
                    At(p,"leonEnd")>At(p,"blackOrb") && At(p,"leonEnd")>At(p,"aldrich") &&
                    p.Steps.Single(s=>s.Key=="leonEnd").Where=="吞噬神明的艾尔德利奇" &&
                    p.Purpose(book.Roads["blackOrb"])==goal,"two separate locations for "+goal);
            }
            c.Facts.Goods[0x400007d1]=1;
            var withKey=Run(Targets("称赞"));
            Check(!Now(withKey,"leon") && !Now(withKey,"tower") && Now(withKey,"orb") &&
                withKey.ActionText(book.Roads["orb"]).Contains("已有升降机房间的钥匙"),"key is not the red orb or the gesture");
            c=Fresh();
            var miracle=Targets("阳光滋润");
            Check(Reward(Run(miracle),"阳光滋润").Where=="传火祭祀场" &&
                !Reward(Run(miracle),"阳光滋润").Action.Contains("击败"),"transposition is at Firelink");
            c.Facts.Fires.Add("罪业之都");
            Check(!Now(Run(miracle),"capital") && Now(Run(miracle),"blackOrb"),"capital fire is sufficient");
            c=Fresh();c.Facts.Dead.Add("yhorm");
            Check(!Now(Run(miracle),"capital") && Now(Run(miracle),"blackOrb"),"Yhorm is sufficient");
            c=Fresh();c.Facts.Goods[0x40000073]=1;
            Check(!Now(Run(miracle),"blackOrb") && Now(Run(miracle),"leonEnd") && !Now(Run(miracle),"orb"),
                "black eye orb skips obtaining it, not using it");
            c.UnclearItems.Add(0x40000073);
            Check(Now(Run(miracle),"blackOrb") && Run(miracle).Scheduled(book.Roads["blackOrb"]).Review &&
                Run(miracle).Stories.Single(s=>s.Story.Id=="Q04").PendingCheck(book.Roads["blackOrb"]),
                "ambiguous black eye orb requires verification");
            c=Fresh();c.Facts.Goods[0x400002d8]=1;
            Check(!Now(Run(miracle),"blackOrb") && !Now(Run(miracle),"leonEnd") && Now(Run(miracle),"ludleth"),
                "stored soul bypasses both visits");

            c=Fresh();c.Facts.Dead.UnionWith(new[]{"watchers","aldrich","yhorm"});
            c.Facts.Fires.Add("罗莎莉亚的寝室");
            var yellow=Targets("黄衣头冠","海泽儿的十字镐","郑重道谢");
            var late=Run(yellow);
            Check(late.Steps.Count(s=>s.Key=="heyselGrub")==1 &&
                late.Steps.Where(s=>s.Item!=null && s.Title!="郑重道谢").All(s=>s.Lap==3 &&
                    s.Where=="罗莎莉亚的寝室" && s.RewardGates.SequenceEqual(new[]{"heyselGrub"})) &&
                Reward(late,"郑重道谢").Lap==4 && !late.Passed("heyselInv"),"gear has a fallback, the gesture does not");
            var mixed=late.Stories.Single(story=>story.Story.Id=="Q14");
            Check(mixed.NeedsCheck && mixed.Check?.Id=="heysel" && mixed.Next.Id=="heyselGrub" &&
                mixed.CanConfirm(mixed.Check) && mixed.RequiredSteps.Single().Id=="heyselGrub",
                "late gear and a missed gesture retain independent actions");
            yellow.Manual.Add(Id("郑重道谢"));
            Check(!Run(yellow).Steps.Any(s=>s.Lap>3),"manual gesture removes replay");
            yellow.Manual.Clear();
            yellow.Completed.Add("heysel");
            Check(Reward(Run(yellow),"郑重道谢").Lap==3 && !Now(Run(yellow),"heyselInv"),"already summoned, check gesture only");
            c=Fresh();
            var stone=Targets("雷方石戒指+2");stone.Deferred.Add("armour");
            var pre=Reward(Run(stone),"雷方石戒指+2");
            Check(pre.Lap==3 && pre.Where=="龙训练场" && pre.Action.Contains("雾门") && !Now(Run(stone),"armour"),
                "third journey ring reachable before Armour");
            stone.Deferred.Clear();c.Facts.Dead.Add("armour");
            var post=Reward(Run(stone),"雷方石戒指+2");
            Check(post.Where=="猎龙铠甲" && post.Action.Contains("回"),"ring return trip after Armour");
            c=Fresh();
            foreach(string preference in new[]{"","end","link","usurp","over"})
            foreach(bool extras in new[]{false,true})
            {
                var empty=Targets();
                empty.Extras=extras;empty.Ending=preference;empty.TryShade=true;
                var nothing=Run(empty);
                Check(nothing.EmptyTracking && nothing.Steps.Count==0 && nothing.Remaining==0 &&
                    !nothing.Stories.Any(s=>s.ThisRound) && !nothing.IncludeExtras && !nothing.ShowShadeOption &&
                    empty.Extras==extras && empty.Ending==preference && empty.TryShade,
                    "no automatic route with zero targets, ending "+preference+", extras "+extras);
            }
            var pinned=Targets();
            pinned.PinnedQuests.Add("Q30");
            Check(!Run(pinned).EmptyTracking && Run(pinned).TrackedStories==1 && Run(pinned).TrackedItems==0,
                "a manually tracked story counts as one target without a tracked item");
            pinned.PinnedQuests.Clear();pinned.ExtraJourneys.Add("Q30");
            Check(!Run(pinned).EmptyTracking && Run(pinned).TrackedStories==1,
                "a manually added journey counts as a target");
            for(int dlc=0;dlc<4;dlc++)
            {
                var all=new HeroPlan{Lap=3,Goal=1,Dlc=dlc};
                var normal=Run(all);
                all.Extras=true;
                var saved=Run(all);
                Check(!saved.IncludeExtras && all.Extras && normal.Steps.Select(s=>(s.Lap,s.Key,s.Optional))
                    .SequenceEqual(saved.Steps.Select(s=>(s.Lap,s.Key,s.Optional))) &&
                    saved.Total==db.Items.Count(i=>i.Dlc==0 || (dlc&i.Dlc)!=0),
                    "full collection ignores previous extras while respecting DLC "+dlc);
            }
            var ending=Targets("生命戒指+3");ending.Ending="end";
            var start=Run(ending);
            Check(At(start,"eyesPickup")>=0 && At(start,"eyes")>At(start,"eyesPickup") && At(start,"end")>At(start,"eyes"),
                "separate pickup, hand-in and ending");
            c.Facts.Goods[0x4000085a]=1;
            var hand=Run(ending);
            Check(!Now(hand,"eyesPickup") && Now(hand,"eyes") && hand.Steps.Single(s=>s.Key=="eyes").Where=="传火祭祀场" &&
                !hand.Steps.Single(s=>s.Key=="eyes").Action.Contains("拾取"),"held eyes only require dialogue");
            c.KeysUncertain=true;
            Check(Run(ending).Scheduled(book.Roads["eyesPickup"]).Review && !Run(ending).Passed("eyesPickup"),
                "uncertain eyes prompt verification");
            c.KeysUncertain=false;
            c.Facts.Goods.Clear();ending.Completed.Add("eyes");
            Check(!Now(Run(ending),"eyesPickup") && !Now(Run(ending),"eyes") && Now(Run(ending),"end"),
                "legacy hand-in retains just the ending choice");
            ending.Completed.Clear();
            Check(Now(Run(ending),"eyesPickup"),"undo hand-in restores the missing check");

            c=Fresh();c.Facts.Dead.UnionWith(new[]{"gundyr","vordt"});
            c.Facts.Fires.UnionWith(new[]{"高墙边塔","不死聚落"});c.Facts.Goods[0x40000836]=1;
            var twenty=Targets("温暖的火","绿花戒指+2","暗方石戒指+2","狼戒指","宠爱戒指+2","幻肢戒指","郑重道谢",
                "钢铁庇佑戒指+2","火方石戒指+2","木纹戒指+2","强力幽邃灵魂","哈维尔戒指+2","魔力方石戒指+2",
                "老者戒指+2","生命戒指+3","贪婪金蛇戒指+2","金石之誓","巨雷枪","雷方石戒指+2","伫立龙徽戒指+2");
            twenty.Ending="end";
            var sample=Run(twenty);
            var tasks=sample.Stories.Where(s=>s.Required).ToArray();
            Check(sample.Steps.Count==70 && sample.Steps.Count(s=>s.Item!=null)==20 &&
                sample.Steps.All(s=>s.Lap==3) && tasks.Length==3 &&
                tasks.SelectMany(s=>s.RequiredSteps).Select(n=>n.Id).OrderBy(k=>k).SequenceEqual(
                new[]{"rosaria","pledge","heyselInv","tongue","heysel","eyesPickup","eyes","end"}.OrderBy(k=>k)),
                "twenty targets, eight actions, three required stories");
            void CheckAltar(Planner plan,string fire)
            {
                var first=Reward(plan,"金石之誓");var last=Reward(plan,"巨雷枪");
                var ring=Reward(plan,"雷方石戒指+2");
                Check(first.Where==fire && last.Where==fire && ring.Where==fire &&
                    plan.Steps.IndexOf(last)==plan.Steps.IndexOf(first)+1 &&
                    plan.Steps.IndexOf(ring)>plan.Steps.IndexOf(last) &&
                    first.Action.Contains("10 枚") && last.Action.Contains("累计 30 枚") && last.Action.Contains("差额") &&
                    !ring.Predecessors.Contains(last.Key),"one altar visit before the rooftop via "+fire);
            }
            CheckAltar(sample,"龙训练场");
            var errands=Targets("金石之誓","巨雷枪","雷方石戒指+2");
            errands.Deferred.Add("armour");
            CheckAltar(Run(errands),"龙训练场");
            c.Facts.Dead.Add("armour");
            errands.Deferred.Clear();
            CheckAltar(Run(errands),"猎龙铠甲");
            c.Facts.Dead.Remove("armour");
            twenty.Extras=true;
            Check(Run(twenty).Steps.Where(s=>!s.Optional).Select(s=>s.Key).SequenceEqual(sample.Steps.Select(s=>s.Key)),
                "optional stories preserve the twenty-target plan");
        }
    }
}
