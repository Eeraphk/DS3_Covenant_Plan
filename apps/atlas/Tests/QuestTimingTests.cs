using System;
using System.Linq;
using System.Collections.Generic;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void TimingTests(Itinerary book)
        {
            LifeTests(book);
            var db=book.Catalog;
            int Id(string name)=>db.Items.Single(i=>i.Name==name).Id;
            HeroPlan Profile(params string[] goals)=>new HeroPlan{Goal=2,Lap=3,Dlc=3,Tracked=goals.Select(Id).ToList()};
            var c=new Character{Journey=3,HistoryReadable=true};
            Planner Run(HeroPlan h)=>new Planner(book,new Journal(),h,c,db.Compare(c));
            QuestState Story(Planner route,string id)=>route.Stories.Single(q=>q.Story.Id==id);
            void Audit(Planner plan,QuestState story)
            {
                var route=plan.Steps.Where(x=>x.Lap==plan.First && x.Item==null).ToList();
                var bars=book.Calendar.For(story.Story.Id,story.Chain);
                int last=-1;
                foreach(var n in story.Chain)
                {
                    var s=route.SingleOrDefault(x=>x.Key==n.Id);
                    if(s==null && plan.Passed(n.Id)) continue;
                    if(s==null) throw new Exception("Missing tracked task "+story.Story.Id+" "+n.Id);
                    if(route.IndexOf(s)<=last) throw new Exception("Story out of order "+story.Story.Id+" "+n.Id);
                    last=route.IndexOf(s);
                    string edition=QuestCalendar.EditionOf(story,n);
                    var scale=new TravelScale(plan,edition,190);
                    var limit=plan.Limit(story,n);
                    if(scale.Place(n)<0 || scale.Stage(n)<0 || s.Where!=n.Fire || s.Location!=plan.Location(n) ||
                        !s.InArea(n.Zone) || !s.InArea(Itinerary.Area(plan.Stage(n))) || s.Action!=plan.ActionText(n) ||
                        !plan.Pending(n).SequenceEqual(s.Predecessors) || s.Predecessors.Any(k=>!route.Take(last).Any(x=>x.Key==k)) ||
                        !bars.Single(b=>b.Keys.Contains(n.Id)).Steps(story).Contains(n) ||
                        s.Timing.Kind!=limit.Kind || limit.Event!=s.Deadline ||
                        limit.Kind!=LimitKind.None && scale.Deadline(limit)<0 ||
                        s.DisplayLimit.Kind!=LimitKind.None && (!s.Warning.Contains(s.DisplayLimit.Label) ||
                            scale.Deadline(s.DisplayLimit)<0 || plan.Marker(story,n).Label!=s.DisplayLimit.Label))
                        throw new Exception("Calendar disagrees with route "+story.Story.Id+" "+n.Id);
                }
            }
            foreach(var q in book.Quests)
            {
                var h=Profile();
                h.PinnedQuests.Add(q.Id);
                if(q.Id=="Q01") h.Ending="usurp";
                if(q.Id=="Q23") h.Ending="end";
                var plan=Run(h);
                Audit(plan,Story(plan,q.Id));
                Check(true,"full route and calendar "+q.Id);
            }
            int checkedItems=0;
            foreach(var item in db.Items)
            {
                var profile=Profile();profile.Tracked.Add(item.Id);
                var singleGoal=Run(profile);
                var owners=new HashSet<string>();
                foreach(var q in singleGoal.Stories.Where(q=>q.ThisRound))
                foreach(var n in q.RequiredSteps)
                {
                    var step=singleGoal.Scheduled(n);
                    if(!owners.Add(n.Id) || step==null || step.Optional || singleGoal.Purpose(n)=="" ||
                        singleGoal.ActionText(n)!=step.Action || singleGoal.Stage(n)!=step.StageFire ||
                        !singleGoal.Pending(n).SequenceEqual(step.Predecessors) || singleGoal.Limit(q,n)!=step.Timing)
                        throw new Exception("Mismatch: "+item.Name+" / "+q.Story.Id+" / "+n.Id);
                }
                checkedItems++;
            }
            Check(checkedItems==934,"single-item goals share one assignment, reason, stage and deadline");
            var covenant=Run(Profile("幻肢戒指","郑重道谢"));
            var finger=Story(covenant,"Q04");
            Check(finger.RequiredSteps.Select(n=>n.Id).SequenceEqual(new[]{"rosaria","pledge"}) &&
                finger.TitleFor(finger.RequiredSteps)=="罗莎莉亚誓约" &&
                covenant.Purpose(book.Roads["pledge"])=="幻肢戒指" &&
                covenant.ActionText(book.Roads["pledge"]).Contains("10 条") &&
                !covenant.Steps.Any(x=>x.Key=="leon"||x.Key=="orb"||x.Key=="leonEnd"),
                "ring and Heysel do not require Leonhard");
            var earlyBow=Run(Profile("暗月誓约鞠躬","郑重道谢"));
            Check(earlyBow.Steps.All(s=>s.Lap==3) && earlyBow.Steps.FindIndex(s=>s.Key=="bow")>=0 &&
                earlyBow.Steps.FindIndex(s=>s.Key=="bow")<earlyBow.Steps.FindIndex(s=>s.Key=="tongue"),"early Sirris before donation");
            Check(Run(Profile("银猫戒指","郑重道谢")).Steps.Any(s=>s.Lap==4),"late Sirris still conflicts");
            var donor=Profile("银猫戒指","郑重道谢");donor.Completed.Add("pledge");
            var result=Run(donor);
            Check(result.Steps.Any(s=>s.Lap==4 && s.Key=="silver") &&
                result.Steps.Any(s=>s.Lap==3 && s.Key=="heyselInv") &&
                !result.Steps.Any(s=>s.Lap==3 && s.Key=="tongue"),"this lap's confirmed contribution alone does not close the summon");
            var revenge=Profile("银猫戒指","郑重道谢");revenge.Completed.Add("leonEnd");
            var lateSummon=Run(revenge);
            Check(lateSummon.Steps.Any(s=>s.Lap>3 && s.Key=="heysel") &&
                !lateSummon.Steps.Any(s=>s.Lap==3 && (s.Key=="heyselInv" || s.Key=="tongue" || s.Key=="heysel")) &&
                Story(lateSummon,"Q14").Check?.Id=="heysel","revenge is past Watchers, check the gesture before replay");
            Check(covenant.ImmediateRisk(book.Roads["pledge"])=="" &&
                covenant.ActionText(book.Roads["pledge"]).Contains("差额"),"one donation warning");
            foreach(var pair in new[]{("黑焰","graveBook"),("魅惑","quelanaBook")})
            {
                var spell=Run(Profile(pair.Item1));
                Check(spell.Steps.Single(s=>s.Key=="graveBook"||s.Key=="quelanaBook").Key==pair.Item2 &&
                    spell.Steps.Single(s=>s.Title==pair.Item1).Where=="传火祭祀场","only the relevant tome "+pair.Item1);
            }
            var salute=Story(Run(Profile("称赞")),"Q04");
            Check(salute.RequiredSteps.Select(n=>n.Id).SequenceEqual(new[]{"leon","orb"}) &&
                salute.TitleFor(salute.Focus)=="李奥纳德","applause stops at the orb");
            Check(Story(Run(Profile("称赞","郑重道谢")),"Q04").Focus.Select(n=>n.Id).SequenceEqual(new[]{"leon","orb"}),
                "a shared room for Heysel does not extend the applause route");
            var miracle=Run(Profile("阳光滋润"));
            Check(Story(miracle,"Q04").RequiredSteps.Any(n=>n.Id=="leonEnd") &&
                miracle.Purpose(book.Roads["leonEnd"])=="阳光滋润","missing miracle requires the finale");
            c.Facts.Goods[0x400002d8]=1;
            var storedSoul=Run(Profile("幻肢戒指","阳光滋润"));
            Check(!Story(storedSoul,"Q04").Focus.Any(n=>n.Id=="leonEnd") &&
                storedSoul.Purpose(book.Roads["ludleth"]).Contains("阳光滋润") &&
                storedSoul.Steps.Single(x=>x.Title=="阳光滋润").RewardGates.SequenceEqual(new[]{"ludleth"}),
                "held soul needs transposition only");
            c.Facts.Goods.Remove(0x400002d8);
            var mixed=Profile("幻肢戒指");mixed.Extras=true;
            var mixedStory=Story(Run(mixed),"Q04");
            Check(mixedStory.Focus.Any(n=>n.Id=="leonEnd") &&
                mixedStory.TitleFor(mixedStory.RequiredSteps)=="罗莎莉亚誓约","optional finale cannot become required");
            foreach(var pair in new[]{("Q33","哈维尔戒指+3"),("Q32","黑魔女帽子"),("Q27","咒术送灵火"),
                ("Q12","光辉龙体石"),("Q20","歌德希尔特对剑"),("Q10","咒术之火"),("Q09","圣女戒指")})
            {
                var soloStory=Story(Run(Profile(pair.Item2)),pair.Item1);
                Check(soloStory.RequiredSteps.Length==1 && soloStory.TitleFor(soloStory.Focus)!=soloStory.Story.Title,
                    "independent task has a focused label "+pair.Item1);
            }
            var ringOnly=Run(Profile("银猫戒指"));
            Check(Story(ringOnly,"Q03").ThisRound && !Story(ringOnly,"Q16").ThisRound &&
                !Story(ringOnly,"Q16").Required && !Story(ringOnly,"Q16").Focus.Any(),
                "bridge help alone never requires the Creighton invasion");
            var lateRing=Profile("银猫戒指");lateRing.Completed.Add("tree");
            Check(!Story(Run(lateRing),"Q13").ThisRound,"shared Sirris steps do not require the fallback Mound-Makers route");
            var shopOnly=Run(Profile("暗色伪装戒指"));
            Check(Story(shopOnly,"Q01").ThisRound && !Story(shopOnly,"Q15").ThisRound &&
                !Story(shopOnly,"Q15").Required,"recruitment for shopping never schedules a Shade route");
            var roof=Run(Profile("原素戒指"));
            Check(roof.Steps.Any(s=>s.Key=="roof") && !Story(roof,"Q22").ThisRound &&
                Story(Run(Profile("呼叫")),"Q22").Required,"an item on the roof never requires trading at the nest");
            var pickOnly=Profile("盗贼短刀");
            var shortThief=Story(Run(pickOnly),"Q06");
            Check(shortThief.Focus.Select(n=>n.Id).SequenceEqual(new[]{"thief"}) &&
                shortThief.Cutoff=="" && !shortThief.Urgent,"a single purchase does not require the outings");
            pickOnly.Completed.Add("thief");
            Check(!Story(Run(pickOnly),"Q06").ThisRound && !Story(Run(pickOnly),"Q06").Complete,
                "an uncollected purchase does not enroll the rest of a completed segment");
            var goalOnly=Profile("郑重道谢");
            var single=Run(goalOnly);
            Check(single.Stories.Where(q=>q.ThisRound).Select(q=>q.Story.Id).SequenceEqual(new[]{"Q14"}) &&
                Story(single,"Q14").Required && !Story(single,"Q15").Urgent &&
                single.Stories.Where(q=>!q.Included).All(q=>!q.Now && !q.NeedsCheck && !q.Urgent),
                "only Heysel is required for Proper Bow, no optional reminders");
            goalOnly.PinnedQuests.Add("Q03");
            Check(Story(Run(goalOnly),"Q03").Spare && !Story(Run(goalOnly),"Q03").ThisRound,
                "a pinned conflict stays in route choices and does not become a reminder");
            var shade=Profile("微笑面具","郑重道谢","黑剑");
            c.Facts.Goods[0x400001ea]=5;
            var early=Run(shade);
            Audit(early,Story(early,"Q15"));
            int At(string id)=>early.Steps.FindIndex(s=>s.Key==id && s.Lap==3);
            var soul=early.Steps.Single(x=>x.Key=="paleSoul");
            Check(At("londorBook")>=0 && At("londorBook")<At("healSigil") && At("paleSoul")<At("healSigil") &&
                At("healSigil")<At("road") && At("road")<At("paleInv") && At("paleInv")<At("heysel") &&
                soul.InArea("不死聚落") && soul.InArea("传火祭祀场") && soul.Location=="不死聚落阶段 · 传火祭祀场" &&
                soul.Timing.Kind==LimitKind.Suggested && early.Steps.Single(s=>s.Key=="paleInv").Timing.Kind==LimitKind.Hard,
                "settlement return and later invasion have distinct places and urgency");
            shade.Completed.Add("shop/隆道尔点字圣典");
            Check(!Run(shade).Steps.Any(x=>x.Key=="londorBook" || x.Key=="paleShop"),"one shared shop check");
            c.Facts.Goods.Clear();
            var solo=Run(Profile("盗贼短刀","咒术送灵火","哈维尔戒指+3","歌德希尔特对剑"));
            Check(!solo.Steps.Any(x=>new[]{"raid1","dunnel","ledo","earlyGotthard","gotthard"}.Contains(x.Key)) &&
                Story(solo,"Q27").Next.Id=="parting" && Story(solo,"Q33").Next.Id=="ledge" &&
                Story(solo,"Q20").Next.Id=="blackHand","independent rewards never force earlier optional events");
            var both=Profile();both.PinnedQuests.AddRange(new[]{"Q05","Q06"});
            var together=Run(both);
            Check(new[]{"dungeon","kitchen"}.All(k=>together.Pending(book.Roads[k]).Contains("return2")) &&
                together.Pending(book.Roads["raid2"]).Contains("firstback"),"rescue is sequenced across both stories");
            var other=Profile();other.PinnedQuests.Add("Q06");
            var thief=Run(other);
            Check(!thief.Steps.Any(s=>s.Key=="tree") && !book.Roads["return2"].Needs.Contains("pontiff") &&
                thief.Pending(book.Roads["return2"]).Contains("pontiff"),"reserve a boss already planned en route to the third outing");
            var rescueReview=Profile();
            rescueReview.PinnedQuests.Add("Q06");
            rescueReview.Completed.Add("dungeon");
            var review=Story(Run(rescueReview),"Q06");
            Check(review.NeedsCheck && !review.PendingCheck(book.Roads["thief"]) &&
                review.PendingCheck(book.Roads["raid2"]) && review.CanConfirm(book.Roads["raid2"]) &&
                review.ReviewNotes[book.Roads["raid2"]].Contains("监牢"),
                "the later rescue check never labels the initial rescue as uncertain");
            var thiefOnly=Run(Profile("刺剑"));
            Check(thiefOnly.Steps.Count(s=>s.Key=="tree")==1 && !thiefOnly.Steps.Any(s=>s.Key=="pontiff") &&
                thiefOnly.Pending(book.Roads["tree"]).Contains("raid1") &&
                thiefOnly.Pending(book.Roads["firstback"]).SequenceEqual(new[]{"raidBoss"}) &&
                thiefOnly.Pending(book.Roads["raidBoss"]).SequenceEqual(new[]{"raid1","tree"}),
                "a first-shop target reserves one concrete fight after dispatch");
            c.Facts.Dead.UnionWith(new[]{"watchers","tree","friede","spear"});
            var late=Run(Profile("郑重道谢","浮空混沌","雷多大锤","累积者","以剑立誓"));
            Check(late.Steps.Single(s=>s.Key=="dunnel").Lap==3 && late.Steps.Single(s=>s.Key=="ledo").Review &&
                late.Steps.Single(s=>s.Key=="ledo").Lap==3 && late.Steps.Single(s=>s.Key=="heysel").Lap==4 &&
                Story(late,"Q13").Chain.Last().Id=="hodrick" && Story(late,"Q20").Chain.First().Id=="gotthard",
                "suggestions, genuine lockouts and alternate routes");
            var missed=Story(late,"Q14");
            Check(!missed.ThisRound && !missed.Urgent && missed.NeedsCheck && missed.Check!=null &&
                late.Steps.Any(s=>s.Lap==4 && s.Blocker==missed.Check.Id),"a real blocked goal keeps one correction, never an urgent action");
            var claws=Profile("傀儡钩爪","微笑面具");
            claws.Completed.Add("healSigil");
            var check=Run(claws);
            Check(check.Steps.Single(s=>s.Title=="傀儡钩爪").Lap==3 && check.Steps.Single(s=>s.Title=="微笑面具").Lap==4 &&
                Story(check,"Q15").Next.Id=="pale2","second encounter can grant claws without granting the outfit");
            claws.Completed.Add("pale2");
            Check(Run(claws).Steps.Single(s=>s.Title=="微笑面具").Lap==4,"second encounter never proves the first");
            var protect=Run(Profile("薄暮护符","幻肢戒指","阳光滋润"));
            Check(protect.Stage(book.Roads["pledge"])=="孪生王子" && protect.Stage(book.Roads["leonEnd"])=="孪生王子" &&
                protect.Steps.Single(s=>s.Key=="leonEnd").Predecessors.Contains("oath"),
                "Leonhard's later return respects a delayed covenant offering after Sirris");
            var gestures=Profile("以剑立誓","战前鞠躬","累积者");
            gestures.Completed.AddRange(new[]{"mound","pale","earlyGotthard"});
            Check(Run(gestures).Steps.All(s=>s.Item!=null && s.Lap==3),"recorded early events never trigger substitute routes");
        }
    }
}
