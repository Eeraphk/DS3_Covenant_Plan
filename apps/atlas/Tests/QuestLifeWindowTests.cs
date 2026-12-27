using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void LifeWindows(string folder)
        {
            var db=new Catalog();
            var c=new Character{Name="模拟角色",Journey=3,Level=120,HistoryReadable=true};
            c.Facts.Goods[0x400001ea]=5;
            c.Facts.Dead.UnionWith(new[]{"gundyr","vordt","sage"});
            c.Facts.Fires.UnionWith(new[]{"不死聚落","磔罚森林","法兰要塞","净身小教会"});
            foreach(var item in db.Items.Where(i=>i.Set!="白影")) c.Add(item.Id,"背包");
            var w=new AtlasWindow(new JournalStore(null));
            SetUp(w);
            w.Present(new List<Character>{c},"demo","test",DateTime.Today,true,10);
            void Click(Button b)
            {
                b.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                w.UpdateLayout();
            }
            void Hover(Button b,RoutedEvent evt)
            {
                b.RaiseEvent(new MouseEventArgs(Mouse.PrimaryDevice,0){RoutedEvent=evt});
                w.UpdateLayout();
            }
            Grid Lane()=>w.GuideRows.Children.OfType<Grid>().Single(x=>(x.Tag as QuestState)?.Story.Id=="Q15");
            Button Pin(string id)=>FindVisualButtons(Lane()).Single(b=>b.Tag is Road[] ns && ns.Any(n=>n.Id==id));
            TextBlock Time(Button b)=>(TextBlock)((StackPanel)b.Content).Children[2];
            Button Badge()=>FindVisualButtons(Lane()).Single(b=>b.Tag is QuestLimit l && l.Event=="watchers");
            bool Fits(TextBlock t)
            {
                var sample=new TextBlock{Text=t.Text,FontSize=t.FontSize,FontWeight=t.FontWeight,FontFamily=t.FontFamily};
                sample.Measure(new Size(double.PositiveInfinity,double.PositiveInfinity));
                return t.ActualWidth+1>=sample.DesiredSize.Width && t.ActualHeight+1>=sample.DesiredSize.Height;
            }
            Click(w.RouteTab);
            w.TargetStories("微笑面具");w.SetTestProgress();
            w.ScopeBox.SelectedIndex=1;
            w.DeskSearch.Text="取得被污染的防火女灵魂";w.FlushDesk();w.UpdateLayout();
            Check(w.StrategyRows.Items.Count==1 && w.LifeDue.Text.Contains("最晚 · 击败深渊监视者前") &&
                !w.Deadline.Text.Contains("建议"),"missable route filter and the detail share the effective limit");
            w.DeskSearch.Clear();w.FlushDesk();w.ScopeBox.SelectedIndex=0;
            Click(w.QuestTab);
            w.GuideScope.SelectedItem="必做支线";
            w.GuideSearch.Text="白色影子";
            w.UpdateLayout();
            Check(w.PreviewPlan.ShopSkipped && FindVisualButtons(Lane()).Count(b=>b.Tag is Road[])==7,
                "the seven-step Pale Shade route omits the unnecessary shop");
            foreach(var size in new[]{(1190,794,"standard"),(740,506,"small"),(1920,1000,"wide")})
            {
                w.Width=size.Item1;w.Height=size.Item2;
                w.UpdateLayout();
                Click(FindVisualButtons(Lane()).Where(b=>AutomationProperties.GetName(b).EndsWith("定位步骤")).ElementAt(2));
                var badge=Badge();
                var label="3·4·5  最晚 · 击败深渊监视者前";
                var pins=new[]{"paleSoul","healSigil","paleInv"}.Select(Pin).ToArray();
                foreach(var tile in pins)
                {
                    var t=Time(tile);
                    Hover(tile,UIElement.MouseEnterEvent);
                    Check(t.Text=="最晚·监视者前" && Fits(t) &&
                        ((TextBlock)badge.Content).Text==label && Fits((TextBlock)badge.Content) &&
                        t.TranslatePoint(new Point(0,t.ActualHeight),Lane()).Y<=badge.TranslatePoint(new Point(),Lane()).Y,
                        size.Item3+" fixed time and shared deadline on "+((Road[])tile.Tag)[0].Id);
                    Hover(tile,UIElement.MouseLeaveEvent);
                }
                Check(((TextBlock)badge.Content).Text==label && Time(Pin("pale2")).Text=="最晚·教宗前" &&
                    Time(Pin("paleSet")).Text.Contains("结局后"),size.Item3+" numbering and two distinct invasion windows");
                Paint(w,folder,"life-shade-"+size.Item3);
                Click(Pin("paleSoul"));
                Check(w.LifePanel.IsVisible && w.LifeDue.Text.Contains("击败深渊监视者前") &&
                    w.LifeStart.Text.Contains("塔的钥匙") && w.LifeAfter.Text.Contains("结局后可做") &&
                    w.LifeRecovery.Text.Contains("治愈选项") && w.LifePanel.ActualWidth<=w.ReadingPane.ActualWidth+1,
                    size.Item3+" all four fields are available in the detail pane");
                var visibleLabels=FindVisualButtons(Lane()).Where(b=>b.IsVisible &&
                    (b.Tag is QuestLimit || AutomationProperties.GetName(b).Contains("前往屏幕外的截止点")))
                    .Select(b=>(TextBlock)b.Content).Where(t=>t.Opacity>0).ToList();
                double right=w.Guide.ActualWidth-w.DeskSide.ActualWidth;
                Check(visibleLabels.Any(t=>t.Text.Contains("3·4·5")) && visibleLabels.All(t=>
                    t.TranslatePoint(new Point(t.ActualWidth,0),w.Guide).X<=right+1 && Fits(t)),
                    size.Item3+" complete endpoint caption stays beside the open detail pane");
                Paint(w,folder,"life-soul-"+size.Item3);
                Click(w.GuideClose);
            }
            w.Width=1190;w.Height=794;w.UpdateLayout();
            Click(Pin("healSigil"));
            Check(w.LifeAfter.Text.Contains("仍有印记") && w.LifeDue.Text.Contains("法兰白影") &&
                !w.Deadline.Text.Contains("建议"),"healing and the actual invasion have separate post-game rules");
            Click(w.GuideClose);
            Click(Pin("paleSet"));
            Check(w.LifeAfter.Text.Contains("结局后可补") && w.LifeAfter.Text.Contains("两次入侵") &&
                w.LifeDue.Text.Contains("开始下一周目之前"),"pickups explain their post-game prerequisite");
            Paint(w,folder,"life-pickup");
            Click(w.GuideClose);
            Click(w.RouteTab);
            w.SetTestProgress("paleInv,pale2",ending:"over");
            Click(w.QuestTab);
            w.GuideScope.SelectedItem="全部支线";w.GuideSearch.Text="白色影子";w.UpdateLayout();
            Click(Pin("paleSet"));
            Check(w.LifeAfter.Text.StartsWith("结局后可补") && !w.PreviewPlan.Passed("paleSet"),
                "choosing an ending does not auto-collect post-game gear");
            Paint(w,folder,"life-after");
            Click(w.GuideClose);Click(w.RouteTab);
            w.DeskSearch.Text="微笑面具";w.FlushDesk();w.UpdateLayout();
            Check(w.StrategyRows.Items.Count>0 && !w.LifePanel.IsVisible,
                "non-story details cannot retain the previous lifecycle");
            w.Close();
        }
    }
}
