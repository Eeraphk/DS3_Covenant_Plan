using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Threading;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void CheckLocated(AtlasWindow w,string name,string from,bool centered=false)
        {
            w.UpdateLayout();
            w.Dispatcher.Invoke(()=>{},DispatcherPriority.ApplicationIdle);
            w.UpdateLayout();
            var selected=w.Items.SelectedItem as Entry;
            var rail=selected?.Item.Kind==Catalog.Extra?w.SupplyGroups:w.Categories;
            var label=rail.ItemContainerGenerator.ContainerFromItem(rail.SelectedItem) as FrameworkElement;
            var view=w.Tiles.IsVisible?w.Tiles:w.Items;
            var row=w.Tiles.IsVisible?(FrameworkElement)VisualChildren<Button>(w.Tiles).FirstOrDefault(b=>b.DataContext==selected):
                w.Items.ItemContainerGenerator.ContainerFromItem(selected) as FrameworkElement;
            bool Visible(FrameworkElement element,FrameworkElement viewport)
            {
                if(element==null || !element.IsVisible || element.ActualHeight<=0) return false;
                double y=element.TranslatePoint(new Point(),viewport).Y;
                return y>=-1 && y+element.ActualHeight<=viewport.ActualHeight+1;
            }
            Check(selected?.Item.DisplayName==name && w.Detail.DataContext==selected && selected.TileSelected &&
                w.ReturnLink.IsVisible && w.ReturnLink.Content.ToString().Contains(from) &&
                w.Search.Text=="" && w.States.SelectedIndex==0 && Visible(label,w.CategoryScroll) &&
                AutomationProperties.GetName(label)==(rail==w.Categories?selected.Item.Kind:selected.Item.Group) &&
                Visible(row,view) && (w.Tiles.IsVisible || ((ListBoxItem)row).IsSelected),
                from+" reveals "+name+" in category, "+(w.Tiles.IsVisible?"grid":"list")+" and detail");
            if(centered)
                Check(Math.Abs(row.TranslatePoint(new Point(0,row.ActualHeight/2),view).Y-view.ActualHeight/2)<3,
                    "center "+name+" in "+(w.Tiles.IsVisible?"grid":"list"));
        }

        static void ItemNavigation(string folder)
        {
            var db=new Catalog();
            var player=new Character{Name="模拟角色",Journey=3,Level=120,HistoryReadable=true};
            foreach(var item in db.Items.Where(i=>i.Name=="匕首" || i.Name=="太阳纹铠甲" || i.Name=="暗月戒指"))
                player.Add(item.Id,"背包");
            Reader.Note(player,0x4000012c,"仓库",3);
            Reader.Note(player,0x4000015e,"背包",2);
            var w=new AtlasWindow(new JournalStore(null));
            SetUp(w);
            w.Present(new List<Character>{player},"demo","test",DateTime.Today,true,10);
            void Click(Button b) { b.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));w.UpdateLayout(); }
            void Escape()
            {
                var key=new KeyEventArgs(Keyboard.PrimaryDevice,PresentationSource.FromVisual(w),0,Key.Escape)
                    {RoutedEvent=Keyboard.PreviewKeyDownEvent};
                w.RaiseEvent(key);
                w.UpdateLayout();
                Check(key.Handled,"escape follows the item return link");
            }
            Button RewardLink(string name)=>FindVisualButtons(w.Timeline).Single(b=>
                AutomationProperties.GetName(b).EndsWith("  "+name) || AutomationProperties.GetName(b)==name);
            void ClickMention(string name)
            {
                var link=w.ItemGuide.Inlines.OfType<Hyperlink>().Single(l=>AutomationProperties.GetName(l)==name);
                link.RaiseEvent(new RoutedEventArgs(Hyperlink.ClickEvent));
                w.UpdateLayout();
            }
            double Reward(string name)
            {
                var button=RewardLink(name);
                if(!button.IsVisible)
                    Click(FindVisualButtons(w.Timeline).Single(b=>AutomationProperties.GetName(b).StartsWith("全部关联奖励") ||
                        AutomationProperties.GetName(b).StartsWith("交换清单")));
                button.BringIntoView();
                w.UpdateLayout();
                double y=button.TranslatePoint(new Point(),w.DeskScroll).Y;
                Click(button);
                return y;
            }
            void Returned(string name,double y)
            {
                w.Dispatcher.Invoke(()=>{},DispatcherPriority.ApplicationIdle);
                w.UpdateLayout();
                var button=RewardLink(name);
                double top=button.TranslatePoint(new Point(),w.DeskScroll).Y;
                Check(button.IsVisible && w.DeskScroll.VerticalOffset>0 &&
                    Math.Abs(top-y)<2 && top>=-1 && top+button.ActualHeight<=w.DeskScroll.ViewportHeight+1,
                    "restore expanded rewards and original screen position of "+name);
            }
            var first=(Entry)w.Items.SelectedItem;
            Check(first.Item.Name=="盗贼短刀" && w.States.SelectedIndex==1,"initial missing-only catalog");
            Click(w.QuestTab);
            w.GuideScope.SelectedIndex=1;
            void OpenNode(string id)
            {
                var pin=FindVisualButtons(w.GuideRows).Single(b=>b.Tag is Road[] nodes && nodes.Any(n=>n.Id==id));
                pin.BringIntoView();w.UpdateLayout();Click(pin);
            }
            OpenNode("exchange");
            string step=w.TaskHeadline.Text;
            double calendarY=w.GuideScroll.VerticalOffset;
            Check(w.Instruction.Text.Contains("返回骨片 → 铁臂套") &&
                FindVisualButtons(w.Timeline).Any(b=>AutomationProperties.GetName(b).StartsWith("交换清单    已收集 1 / 13")) &&
                !FindVisualButtons(w.Timeline).Any(b=>AutomationProperties.GetName(b).Contains("硬皮套装")),
                "nest shows a concrete example and thirteen unique rewards without the shop helm");
            Paint(w,folder,"nest");
            double originalY=Reward("太阳纹盾");
            Paint(w,folder,"quest-shield");
            CheckLocated(w,"太阳纹盾","支线任务",true);
            Check(!first.TileSelected,"old catalog selection clears on quest jump");
            Click(w.ReturnLink);
            Returned("太阳纹盾",originalY);
            Check(w.Guide.IsVisible && w.Desk.IsVisible && w.TaskHeadline.Text==step &&
                w.Items.SelectedItem==first && w.States.SelectedIndex==1,"return to the same quest step and prior missing-only selection");
            originalY=Reward("人脸“谢谢你”");
            CheckLocated(w,"人脸“谢谢你”","支线任务");
            Escape();
            Returned("人脸“谢谢你”",originalY);
            Paint(w,folder,"quest-reward-return");
            Check(calendarY>0 && Math.Abs(calendarY-w.GuideScroll.VerticalOffset)<2,"return keeps the background quest calendar at the source");
            originalY=Reward("铁腿甲");
            CheckLocated(w,"铁腿甲","支线任务");
            Check(w.ItemGuide.Text=="在屋顶鸟巢放下巨人树种子交换。","material hyperlink preserves the original sentence");
            Paint(w,folder,"nest-seed-link");
            ClickMention("巨人树种子");
            CheckLocated(w,"巨人树种子","铁腿甲");
            Paint(w,folder,"nest-seed");
            Click(w.ReturnLink);
            CheckLocated(w,"铁腿甲","支线任务");
            Escape();
            Returned("铁腿甲",originalY);
            originalY=Reward("秘藏的祝福");
            CheckLocated(w,"秘藏的祝福","支线任务");
            Click(w.ReturnLink);
            Returned("秘藏的祝福",originalY);
            originalY=Reward("铁头盔（太阳套装）");
            CheckLocated(w,"铁头盔（太阳套装）","支线任务");
            ClickMention("雷壶");
            CheckLocated(w,"雷壶","铁头盔（太阳套装）");
            Escape();Escape();
            Returned("铁头盔（太阳套装）",originalY);
            Reward("太阳纹铠甲");
            CheckLocated(w,"太阳纹铠甲","支线任务");
            Click(w.Related.Children.OfType<Button>().Single(b=>AutomationProperties.GetName(b).StartsWith("铁腿甲")));
            CheckLocated(w,"铁腿甲","支线任务");
            Click(w.ReturnLink);
            Check(w.Guide.IsVisible && w.TaskHeadline.Text==step && w.Items.SelectedItem==first,
                "related armor keeps the original quest return target");
            Click(w.GuideClose);
            OpenNode("thief");
            Click(FindVisualButtons(w.Timeline).Single(b=>AutomationProperties.GetName(b).StartsWith("完整攻略与分支")));
            originalY=Reward("铁头盔（硬皮套装）");
            CheckLocated(w,"铁头盔（硬皮套装）","支线任务");
            Check(w.ItemGuide.Text.Contains("葛雷瑞特") && !w.ItemGuide.Inlines.OfType<Hyperlink>().Any(),"normal helm has no urn trade link");
            Click(w.ReturnLink);
            Returned("铁头盔（硬皮套装）",originalY);
            Check(FindVisualButtons(w.Timeline).Single(b=>AutomationProperties.GetName(b).StartsWith("完整攻略与分支"))
                .Content.ToString().EndsWith("－"),"retains both the reference guide and the ordinary reward section");
            Click(w.GuideClose);
            Click(w.IndexTab);
            Click(w.ViewButton);
            w.Categories.SelectedIndex=4;
            w.Search.Text="生命戒指";w.FlushSearch();
            w.Zones.SelectedItem="传火祭祀场";w.Editions.SelectedIndex=1;w.Cycles.SelectedIndex=1;
            var saved=w.Items.SelectedItem;
            Check(saved!=null,"grid starts with a filtered ring");
            Click(w.QuestTab);
            Click(FindVisualButtons(w.GuideRows).Single(b=>b.Tag is Road[] nodes && nodes.Any(n=>n.Id=="exchange")));
            Reward("太阳纹盾");
            CheckLocated(w,"太阳纹盾","支线任务",true);
            Paint(w,folder,"quest-shield-grid");
            w.Width=740;w.Height=506;
            w.UpdateLayout();
            Escape();
            Paint(w,folder,"nest-small");
            Reward("太阳纹盾");
            Paint(w,folder,"quest-shield-grid-small");
            CheckLocated(w,"太阳纹盾","支线任务",true);
            Click(w.ViewButton);
            CheckLocated(w,"太阳纹盾","支线任务");
            Click(w.ViewButton);
            CheckLocated(w,"太阳纹盾","支线任务");
            Click(w.ReturnLink);
            Click(w.IndexTab);
            Check(w.Tiles.IsVisible && w.Categories.SelectedIndex==4 && w.Zones.SelectedItem.ToString()=="传火祭祀场" &&
                w.Editions.SelectedIndex==1 && w.Cycles.SelectedIndex==1 && w.States.SelectedIndex==1 &&
                w.Search.Text=="生命戒指" && w.Items.SelectedItem==saved && w.Detail.DataContext==saved,
                "return restores grid, search, filters and ring selection");
            Click(w.ViewButton);
            w.Zones.SelectedIndex=0;w.Cycles.SelectedIndex=0;
            Click(w.Related.Children.OfType<Button>().Single(b=>AutomationProperties.GetName(b).StartsWith("生命戒指+3")));
            Check(w.Search.Text=="生命戒指" && w.States.SelectedIndex==1 && w.Editions.SelectedIndex==1 &&
                ((Entry)w.Items.SelectedItem).Item.Name=="生命戒指+3" && w.Detail.DataContext==w.Items.SelectedItem,
                "an in-list related ring retains compatible filters and selects the exact variant");
            Escape();
            Check(w.Items.SelectedItem==saved && !w.ReturnLink.IsVisible,"escape restores the original ring");
            w.Search.Text="__empty";w.FlushSearch();
            Click(w.PactTab);
            w.DeskSearch.Text="约定之证";w.FlushDesk();
            Click((Button)w.Pointers.Children[0]);
            CheckLocated(w,"暗月戒指","誓约管理",true);
            Click(w.ReturnLink);
            Check(w.Items.SelectedIndex==-1 && w.Detail.DataContext==null && w.Search.Text=="__empty",
                "restore an empty catalog without a stale detail");
            Click(w.ShowItem);
            CheckLocated(w,"约定之证","誓约管理");
            Click(w.ReturnLink);
            Click(w.TrophyTab);
            w.DeskSearch.Text="所有的肢体动作";w.FlushDesk();
            var pointer=(Button)w.Pointers.Children[0];
            var gesture=AutomationProperties.GetName(pointer).Split(' ')[0];
            Click(pointer);
            CheckLocated(w,gesture,"成就进度");
            Click(w.ReturnLink);
            Click(w.MissingOnly);
            var missing=w.LineName.Text;
            Click(w.ShowItem);
            CheckLocated(w,missing,"成就进度");
            Click(w.ReturnLink);
            Check(w.ScopeBox.SelectedIndex==3 && w.LineName.Text==missing,"return to the same missing achievement item");
            Click(w.IndexTab);
            w.Width=1190;w.Height=793;w.UpdateLayout();
            w.TargetStories("太阳纹盾");
            Click(w.RouteTab);
            w.DeskSearch.Text="在鸟巢交换物品";w.FlushDesk();w.UpdateLayout();
            Check(w.LineName.Text=="在鸟巢交换物品" && w.Instruction.Text.Contains("未强化托钵杖 → 太阳纹盾"),
                "planned visit names the requested trade instead of an unrelated example");
            originalY=Reward("人脸“谢谢你”");
            CheckLocated(w,"人脸“谢谢你”","周目规划");
            Click(w.ReturnLink);
            Returned("人脸“谢谢你”",originalY);
            Check(w.DeskSearch.Text=="在鸟巢交换物品","journey return keeps its search");
            w.DeskSearch.Text="太阳纹盾";w.FlushDesk();w.UpdateLayout();
            Check(w.LineName.Text=="太阳纹盾" && w.Pointers.Children.Count==1,"required trade has a direct material link");
            Click((Button)w.Pointers.Children[0]);
            CheckLocated(w,"托钵杖","周目规划");
            Click(w.ReturnLink);
            Check(w.LineName.Text=="太阳纹盾","material returns to its journey reward");
            Click(w.IndexTab);
            w.TargetStories();
            Click(w.QuestTab);
            w.GuideScope.SelectedIndex=1;
            OpenNode("exchange");
            originalY=Reward("人脸“谢谢你”");
            Click(w.Pin);
            Click(w.ReturnLink);
            Check(w.Guide.IsVisible && w.Desk.IsVisible && w.GuideScope.SelectedIndex==1,
                "adding the first tracked item preserves the open story");
            Returned("人脸“谢谢你”",originalY);
            w.Close();
        }
    }
}
