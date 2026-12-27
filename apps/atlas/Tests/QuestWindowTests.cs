using System;
using System.Linq;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        internal void SetTestProgress(string completed="",string delayed="",string ending="")
        {
            if(completed!="") hero.Completed.AddRange(completed.Split(','));
            if(delayed!="") hero.Deferred.Add(delayed);
            hero.Ending=ending;
            ResetCalendar();
            Replan(true);
        }
        internal Planner PreviewPlan=>plan;
    }

    internal static partial class Tests
    {
        static void QuestWindows(string folder)
        {
            var c=new Character{Name="模拟角色",Level=105,Journey=3,HistoryReadable=true};
            c.Facts.Goods[0x400001ea]=5;
            c.Facts.Dead.UnionWith(new[]{"gundyr","vordt","sage"});
            c.Facts.Fires.UnionWith(new[]{"不死聚落","磔罚森林","法兰要塞","净身小教会"});
            var store=new JournalStore(null);
            var w=new AtlasWindow(store);
            SetUp(w);
            var second=new Character{Index=1,Name="第二角色",Level=40,Journey=1,HistoryReadable=true};
            second.Add(0x60000012,"动作栏");
            w.Present(new List<Character>{c,second},"demo","test",DateTime.Today,true,10);
            var hero=store.Plan;
            void Click(Button button)
            {
                button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                w.UpdateLayout();
            }
            Button Pin(string key)=>FindVisualButtons(w.GuideRows).Single(b=>b.Tag is Road[] nodes && nodes.Any(n=>n.Id==key));
            void SelectRoute(params string[] names)
            {
                if(w.GuideClose.IsVisible) Click(w.GuideClose);
                Click(w.RouteTab);w.TargetStories(names);w.SetTestProgress();
                w.UpdateLayout();
            }
            void TestShade(bool value)
            {
                w.TryShade.IsChecked=value;w.TryShade.RaiseEvent(new RoutedEventArgs(CheckBox.ClickEvent));w.UpdateLayout();
            }
            Button ShadeLink()=>FindVisualButtons(w.Timeline).SingleOrDefault(b=>
                System.Windows.Automation.AutomationProperties.GetName(b).Contains("同一周目获取设置"));
            Click(w.RouteTab);
            Click(w.OptionsButton);
            w.ExtraBox.SelectedIndex=1;
            w.FinalBox.SelectedIndex=2;
            w.UpdateLayout();
            Check(w.ExtraBox.IsVisible && w.ExtraRangeLabel.IsVisible && w.DlcBox.IsVisible &&
                !w.TryShade.IsVisible && !w.ShadeHint.IsVisible,"achievement mode exposes only optional story scope");
            Paint(w,folder,"options-optional");
            w.GoalBox.SelectedIndex=2;
            w.UpdateLayout();
            Check(w.GoalBox.SelectedItem.ToString().EndsWith("0") && w.StrategyRows.Items.Count==0 &&
                w.TrackingHint.IsVisible && !w.ExtraBox.IsVisible && !w.FinalBox.IsVisible && !w.DlcBox.IsVisible &&
                !w.PlanCalendar.IsVisible && hero.Extras && hero.Ending=="end","zero targets suppress automatic steps and irrelevant options");
            Click(w.OptionsButton);
            Check(w.EmptyDesk.IsVisible && w.EmptyDesk.Text.Contains("暂无追踪") && w.StartIndex.IsVisible &&
                !w.ReadingPane.IsVisible && w.RestTip.Text.Contains("加入追踪"),"empty tracking gives one route to the catalog");
            Paint(w,folder,"tracking-empty");
            Click(w.StartIndex);
            w.Search.Text="暗月戒指";w.FlushSearch();
            Click(w.Pin);
            Click(w.RouteTab);
            Check(w.GoalBox.SelectedItem.ToString().EndsWith("1") && w.PreviewPlan.Steps.Any(s=>s.Item?.Name=="暗月戒指"),
                "tracking a first target resumes planning");
            Click(w.IndexTab);Click(w.Pin);Click(w.RouteTab);
            Check(w.PreviewPlan.EmptyTracking && w.StrategyRows.Items.Count==0 && w.StartIndex.IsVisible,
                "removing the last target clears the route again");
            w.GoalBox.SelectedIndex=0;
            Click(w.OptionsButton);
            Check(w.FinalBox.SelectedIndex==2 && w.ExtraBox.SelectedIndex==1 && w.StrategyRows.Items.Count>0,
                "returning to achievements restores the earlier settings");
            w.GoalBox.SelectedIndex=1;
            w.UpdateLayout();
            Check(w.DlcBox.IsVisible && w.PlanCalendar.IsVisible && w.OptionsHeading.Text=="收集范围" &&
                !w.ExtraBox.IsVisible && !w.ExtraHint.IsVisible && !w.ExtraRangeLabel.IsVisible &&
                w.TryShade.IsVisible && w.ShadeHint.Text.Contains("默认分两周目"),"full collection has one scope and a contextual trial");
            w.FinalBox.SelectedIndex=0;w.DlcBox.SelectedIndex=0;
            Paint(w,folder,"options-full");
            w.Width=740;w.Height=506;w.UpdateLayout();
            w.ShadeOptions.BringIntoView();
            Paint(w,folder,"options-full-small");
            Check(w.TryShade.TranslatePoint(new Point(),w.DeskScroll).Y>=0 &&
                w.ShadeHint.TranslatePoint(new Point(0,w.ShadeHint.ActualHeight),w.DeskScroll).Y<=w.DeskScroll.ActualHeight+1,
                "both the opt-in and explanation fit the small planning pane");
            w.Width=1190;w.Height=794;
            Click(w.PlanCalendar);
            Check(w.GuidePlan.Content.ToString().Contains("全收集 · 仅本体"),"calendar shows the full-collection scope");
            Click(w.GuidePlan);
            w.DlcBox.SelectedIndex=3;
            SelectRoute("银猫戒指","郑重道谢");
            w.SetTestProgress(delayed:"sirris");
            Click(w.OptionsButton);
            Check(w.BranchNote.Text.Contains("海泽尔") && w.BranchNote.Text.Contains("少用 1 轮") &&
                w.PreviewPlan.Steps.Single(s=>s.Title=="郑重道谢").Lap==3,"automatic shorter branch visible");
            w.PathBox.SelectedIndex=1;
            Check(w.BranchNote.Text.Contains("多 1 轮") && w.PreviewPlan.Steps.Max(s=>s.Lap)==5,
                "manual choice displays its extra journey");
            Paint(w,folder,"branch-manual");
            w.PathBox.SelectedIndex=0;
            Check(w.PreviewPlan.Steps.Max(s=>s.Lap)==4,"restoring auto shortens route again");

            SelectRoute("战前鞠躬","微笑面具");
            if(!w.Choices.IsVisible) Click(w.OptionsButton);
            Check(!w.TryShade.IsVisible && !w.ShadeHint.IsVisible && w.ExtraBox.IsVisible,
                "even the exact pair does not show a trial outside full collection");
            Click(w.QuestTab);Click(Pin("pale"));
            Check(ShadeLink()==null,"tracked story has no link to a hidden trial");
            Click(w.RouteTab);
            var seen=hero.Seen;
            hero.Seen=new Catalog().Items.Select(i=>i.Id).Except(hero.Tracked).ToList();
            w.GoalBox.SelectedIndex=1;
            Click(w.QuestTab);Click(Pin("pale"));
            Check(ShadeLink()!=null,"eligible full collection offers the same choice from the story");
            Click(ShadeLink());
            Check(w.TryShade.IsVisible && w.TryShade.IsChecked==false && w.PreviewPlan.Steps.Max(s=>s.Lap)==4,"trial starts unchecked");
            TestShade(true);
            Check(w.PreviewPlan.ShadeCombined && w.ShadeHint.Text.Contains("尚未实测") &&
                w.PreviewPlan.Steps.All(s=>s.Lap==3 && s.Key!="healSigil"),"trial requires explicit selection");
            w.GoalBox.SelectedIndex=2;w.UpdateLayout();
            Check(!w.TryShade.IsVisible && !w.PreviewPlan.ShadeCombined && hero.TryShade,"switching goals suspends the trial");
            w.GoalBox.SelectedIndex=1;w.UpdateLayout();
            Check(w.TryShade.IsChecked==true && w.PreviewPlan.ShadeCombined,"returning to full collection resumes this character's choice");
            w.Slots.SelectedIndex=1;w.GoalBox.SelectedIndex=1;Click(w.OptionsButton);
            Check(!w.TryShade.IsVisible && !store.Plan.TryShade && !w.PreviewPlan.ShadeCombined,
                "another character who has the gesture sees no inherited trial");
            w.Slots.SelectedIndex=0;Click(w.OptionsButton);
            Check(w.TryShade.IsVisible && w.TryShade.IsChecked==true && w.PreviewPlan.ShadeCombined,
                "returning to the original character restores only that character's choice");
            Click(w.QuestTab);
            Click(Pin("shadePeace1"));
            Check(w.TaskHeadline.Text.Contains("第一次赎罪") && w.Instruction.Text.Contains("恢复友好") &&
                w.PlaceTag.Text.Contains("原剧情第 5 步"),"trial has a visible first recovery");
            Paint(w,folder,"shade-trial");
            void VerifyIndex()
            {
                w.UpdateLayout();
                var row=w.GuideRows.Children.OfType<Grid>().Single(g=>(g.Tag as QuestState)?.Story.Id=="Q15");
                var index=FindVisualButtons(row).Where(b=>System.Windows.Automation.AutomationProperties.GetName(b)
                    .EndsWith("定位步骤")).ToArray();
                var last=index.Last();
                var bounds=((FrameworkElement)last.Parent).ActualWidth;
                Check(index.Length==10 && last.TranslatePoint(new Point(last.ActualWidth,0),(FrameworkElement)last.Parent).X<=bounds+.1,
                    "all trial numbers visible at width "+w.Width);
            }
            VerifyIndex();
            w.Width=760;w.Height=556;w.UpdateLayout();
            Paint(w,folder,"shade-trial-small");
            VerifyIndex();
            w.Width=1190;w.Height=794;w.UpdateLayout();
            Click(Pin("shadePeace2"));
            Check(w.TaskHeadline.Text.Contains("第二次赎罪") && w.LineLocation.Text.Contains("颓旧桥端"),
                "trial has a distinct second recovery");
            Click(w.OpenStory);
            Check(w.StoryCards.Children.Count==10,"trial branch retains ten cards");
            Click(w.StoryBack);
            Click(w.RouteTab);
            w.SetTestProgress("shadeStart1,paleInv");
            w.GoalBox.SelectedIndex=2;
            Click(w.OptionsButton);
            Check(!w.TryShade.IsVisible && w.ShadeRecovery.IsVisible && w.ShadeRecovery.Text.Contains("赎罪"),
                "pending recovery remains visible when the option is hidden");
            hero.Seen=seen;

            SelectRoute("黄衣头冠","海泽儿的十字镐","郑重道谢");
            w.SetTestProgress("leonEnd,yhorm");
            Click(w.QuestTab);
            Click(Pin("heyselGrub"));
            Check(w.TaskHeadline.Text.Contains("装备掉落") && w.PlaceTag.Text.Contains("黄衣头冠") &&
                w.PlaceTag.Text.Contains("海泽儿的十字镐") && !w.Condition.Text.Contains("升阶"),"single alternative for both items");
            Paint(w,folder,"heysel-gear");
            Click(w.GuideClose);
            w.GuideScope.SelectedItem="待核对";
            Click(Pin("heysel"));
            Check(w.Instruction.Text.Contains("动作栏") && w.Condition.Text.Contains("推断") &&
                w.ConfirmQuest.IsVisible,"mixed gear route preserves the gesture check and inference source");
            Paint(w,folder,"heysel-review");
            Click(w.ConfirmQuest);
            Check(w.PreviewPlan.Steps.All(s=>s.Lap==3) && w.PreviewPlan.Steps.Any(s=>s.Key=="heyselGrub"),
                "checking the gesture removes replay but keeps current equipment");

            SelectRoute("黄衣头冠","郑重道谢","银猫戒指");
            w.SetTestProgress("watchers");
            Click(w.QuestTab);
            w.GuideScope.SelectedItem="待核对";
            Click(Pin("heysel"));
            Click(FindVisualButtons(w.Timeline).Single(b=>System.Windows.Automation.AutomationProperties.GetName(b).Contains("只记录动作")));
            Check(w.PreviewPlan.Has(0x60000010) && !w.PreviewPlan.Passed("heysel") &&
                !w.PreviewPlan.Passed("tongue") && w.PreviewPlan.Steps.Single(s=>s.Title=="银猫戒指").Lap==3,
                "historical gesture does not record this journey's summon or donation");
            Click(w.RouteTab);w.ScopeBox.SelectedIndex=4;
            w.DeskSearch.Text="郑重道谢";w.FlushDesk();
            Check(w.LineName.Text=="郑重道谢" && w.CheckOff.Content.ToString()=="撤销标记",
                "historical shortcut exposes undo in normal completion history");
            Click(w.CheckOff);
            Check(!w.PreviewPlan.Has(0x60000010) && w.PreviewPlan.Steps.Single(s=>s.Title=="郑重道谢").Lap==4,
                "undo restores the gesture after the closed window");
            w.DeskSearch.Clear();w.FlushDesk();w.ScopeBox.SelectedIndex=0;

            SelectRoute("银猫戒指","克雷顿铁面罩");
            Click(w.QuestTab);Click(Pin("silver"));
            var shared=FindVisualButtons(w.Timeline).Single(b=>System.Windows.Automation.AutomationProperties.GetName(b).Contains("共用这一步"));
            Click(shared);
            Check(w.StoryTitle.Text.Contains("克雷顿") && w.PreviewPlan.Steps.Count(s=>s.Key=="silver")==1,
                "one bridge task links both stories");
            Click(w.StoryBack);
            SelectRoute("阳光滋润");
            Click(w.QuestTab);Click(Pin("blackOrb"));
            Check(w.Instruction.Text.Contains("罪业之都") && w.LineLocation.Text.Contains("罗莎莉亚的寝室"),
                "orb pickup describes the real prerequisite and location");
            Click(Pin("leonEnd"));
            Check(w.Instruction.Text.Contains("王女寝室") && !w.Instruction.Text.Contains("献舌") &&
                w.LineLocation.Text.Contains("艾尔德利奇"),"revenge uses the correct return trip");
            Paint(w,folder,"leonhard-return");

            SelectRoute("上级骑士头盔");
            w.SetTestProgress("anri,anri2,findAnri,horace,meet,saveAnri,assistAnri,aldrich");
            Click(w.QuestTab);Click(Pin("anriSword"));
            Check(w.ConfirmQuest.IsVisible && w.Instruction.Text.Contains("鲁道斯") &&
                w.LineLocation.Text.Contains("祭祀场") && w.PreviewPlan.NextQuest()?.Node.Id=="anriSword",
                "legacy Anri assistance exposes this journey's sword hand-in");
            Click(w.ConfirmQuest);Click(Pin("anriHollow"));
            Button Destination(string name)=>FindVisualButtons(w.Timeline).Single(b=>
                System.Windows.Automation.AutomationProperties.GetName(b)==name);
            Check(w.Instruction.Text.Contains("图纹盾") && w.Instruction.Text.Contains("熏烟湖") &&
                w.LineLocation.Text.Contains("幽邃教堂") && w.ConfirmQuest.IsVisible,
                "hostile Anri instructions present the alternatives together");
            Click(Destination("未报信 · 幽邃教堂"));
            Check(w.GuideProgress.Text.Contains("幽邃教堂") && w.BrowsedRegion=="幽邃教堂",
                "the unreported Horace branch points to Cathedral of the Deep");
            Paint(w,folder,"anri-cathedral");
            Click(Destination("已报信 · 熏烟湖"));
            Check(w.GuideProgress.Text.Contains("废弃地下墓地") && !w.PreviewPlan.Passed("anriHollow"),
                "the reported Horace branch points to Abandoned Tomb without changing progress");
            Click(w.ConfirmQuest);Click(Pin("anriSet"));
            Check(w.ConfirmQuest.IsVisible && w.Instruction.Text.Contains("侍女") &&
                w.LineLocation.Text.Contains("祭祀场"),"the post-combat visit leads back to the handmaid");
            Paint(w,folder,"anri-shop");
            SelectRoute("修女风帽");
            w.SetTestProgress("friede");
            Click(w.PlanCalendar);Click(Pin("friedeSet"));
            Check(w.LineLocation.Text.Contains("传火祭祀场") && w.GuideAxis.Children.Count==12,
                "the post-Friede shop visit opens at Firelink in the base chapter");

            SelectRoute("幻肢戒指","郑重道谢");
            w.SetTestProgress("pledge,heyselInv");
            Click(w.QuestTab);
            Click(Pin("tongue"));
            Check(w.Instruction.Text.Contains("推断") && w.Instruction.Text.Contains("一阶") &&
                !w.ConfirmQuest.IsVisible,"a derived contribution is not an editable save fact");
            Paint(w,folder,"source-inferred");

            c.Facts.Goods[0x4000085a]=1;
            SelectRoute("生命戒指+3");
            w.SetTestProgress(ending:"end");
            Click(w.QuestTab);Click(Pin("eyes"));
            Check(w.Instruction.Text.Contains("希望火焰熄灭") && !w.Instruction.Text.Contains("拾取") &&
                w.ConfirmQuest.IsVisible,"held eyes present hand-in without a second trip");
            Click(w.ConfirmQuest);
            Check(w.PreviewPlan.Stories.Single(s=>s.Story.Id=="Q23").RequiredSteps.Single().Id=="end",
                "confirming hand-in leaves the ending choice");

            SelectRoute("暗胧");
            w.SetTestProgress("wedding,kiln");
            Click(w.QuestTab);Click(Pin("yuriaSummon"));
            Check(w.Instruction.Text.Contains("白符") && w.LineLocation.Text.Contains("初始之火的火炉") &&
                w.ConfirmQuest.IsVisible,"a collection route shows Yuria's summon before the final battle");
            Paint(w,folder,"yuria-summon");
            SelectRoute("摩利安刃剑");
            w.SetTestProgress("orbeck,yuria");
            Click(w.QuestTab);Click(Pin("morionPact"));
            Check(w.Instruction.Text.Contains("都在祭祀场") && w.ConfirmQuest.IsVisible,
                "the Morion route exposes the commission before buying out Orbeck");
            Paint(w,folder,"orbeck-request");

            SelectRoute("刺剑");
            w.SetTestProgress("thief,loretta");
            w.DeskSearch.Text="让葛雷瑞特第一次外出";w.FlushDesk();w.UpdateLayout();
            Check(w.CheckOff.IsVisible && w.Instruction.Text.Contains("咒蚀大树"),
                "the route desk names the first outing's boss before dispatch");
            Click(w.CheckOff);
            Check(store.Plan.FirstOuting.FirstOrDefault()=="tree" && store.Plan.Completed.Contains("raid1"),
                "dispatch from the route desk records the first fight");
            w.DeskSearch.Clear();w.FlushDesk();
            c.Facts.Dead.Add("tree");w.SetTestProgress();
            Click(w.QuestTab);Click(Pin("raidBoss"));
            Check(w.Instruction.Text.Contains("咒蚀大树") && w.Instruction.Text.Contains("新增") &&
                w.ConfirmQuest.IsVisible && !w.PreviewPlan.Passed("firstback"),
                "first fight is visible from the calendar without claiming a safe return");
            Paint(w,folder,"greirat-first");
            c.Facts.Dead.Remove("tree");
            SelectRoute();
            w.GoalBox.SelectedIndex=0;
            w.ExtraBox.SelectedIndex=1;
            w.SetTestProgress("thief,loretta,raid1,raidBoss,firstback,onion,well,cold,pontiff,aldrich");
            w.DeskSearch.Text="小偷第二次外出";w.FlushDesk();w.UpdateLayout();
            Check(w.LineName.Text.Contains("老恶魔王") && w.Deadline.Text.Contains("葛雷瑞特") &&
                w.NextLinks.Children.OfType<Button>().Any(b=>b.ToolTip?.ToString().Contains("葛雷瑞特")==true),
                "the reserved boss can be found by trip name and links to the merchant reminder");
            Paint(w,folder,"greirat-reserved");
            w.DeskSearch.Clear();w.FlushDesk();
            Click(w.QuestTab);Click(Pin("raid2"));
            Paint(w,folder,"greirat-raid");
            Check(w.LineName.Text.Contains("葛雷瑞特") && w.Instruction.Text.Contains("厨房") &&
                w.Instruction.Text.Contains("老恶魔王"),"Greirat's detail names the reserved fight and rescue");
            Check(w.ConfirmQuest.IsVisible && !w.PreviewPlan.Steps.Any(s=>s.Key=="raid3"),
                "achievement extras expose the second outing without adding a third trip");
            Click(w.ConfirmQuest);Click(Pin("return2"));
            Paint(w,folder,"greirat-return");
            Check(w.Instruction.Text.Contains("老恶魔王") && !w.Instruction.Text.Contains("教宗") &&
                w.Instruction.Text.Contains("铁匠") && !w.ConfirmQuest.IsVisible &&
                store.Plan.SecondOuting.FirstOrDefault()=="oldking",
                "Greirat's return waits for the reserved boss after Pontiff");
            c.Facts.Dead.Add("oldking");
            w.SetTestProgress();
            Click(Pin("return2"));
            Check(w.Instruction.Text.Contains("新增") && w.Instruction.Text.Contains("铁匠") &&
                w.ConfirmQuest.IsVisible && !w.PreviewPlan.Passed("return2"),
                "a new boss kill opens the manual shop check without issuing another fight");
            Paint(w,folder,"greirat-back");
            w.Close();
        }
    }
}
