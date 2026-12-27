using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using Forms = System.Windows.Forms;

namespace EmberAtlas
{
    public partial class ScanWindow : Window
    {
        readonly string previous;
        readonly List<string> files=new List<string>();
        CancellationTokenSource running;
        bool blocked;
        bool ending;
        string folder="";
        internal Scan Result { get; private set; }
        internal string SourcePath => Sources.SelectedIndex<0 ? "" : files[Sources.SelectedIndex];
        internal bool Remembered { get; private set; }
        internal ScanWindow(string prior) : this()
        {
            previous=prior;
            CheckGame();
        }
        private ScanWindow()
        {
            InitializeComponent();
            SourceInitialized+=(s,e)=>Program.Frame(this);
            Closing+=(s,e)=>{if (running!=null) { e.Cancel=true; Stop(); }};
            Height=Math.Min(Height,SystemParameters.WorkArea.Height);
            Width=Math.Min(Width,SystemParameters.WorkArea.Width);
        }
        static string Reason(Exception error)
        {
            if (error is CryptographicException || error is System.Text.DecoderFallbackException)
                return "无法读取原版存档的内容。请确认游戏版本与文件完整性。";
            if (error is UnauthorizedAccessException) return "无权读取原档或写入备份，请检查本机目录权限。";
            if (error is FileNotFoundException || error is DirectoryNotFoundException)
                return "文件或文件夹不存在，请重新选择。";
            if (error is IOException || error is InvalidDataException) return error.Message;
            return "无法完成检测，请检查存档版本、目录和磁盘空间。";
        }
        bool OneShot => InGame.IsChecked==true;
        void ModeChanged(object sender,RoutedEventArgs e)
        {
            if (running==null) CheckGame();
        }
        bool CanCopyNow()
        {
            try { Guard.Verify(OneShot); return true; }
            catch(Exception ex)
            {
                blocked=true;
                Choices.IsEnabled=false;
                Status.Text=Reason(ex);
                Start.Content="重新检查游戏";
                Start.IsEnabled=true;
                return false;
            }
        }
        void CheckGame()
        {
            if(!CanCopyNow()) return;
            blocked=false;
            Choices.IsEnabled=true;
            Start.Content="备份并检测";
            try
            {
                if (folder=="") folder=Preferences.LastDirectory();
                Where.Text=folder==""?"第一次检测，请先选择本机目录":folder;
                Where.ToolTip=folder;
                string last=SourcePath==""?previous:SourcePath;
                Sources.Items.Clear(); files.Clear();
                foreach(var file in Backup.Discover(OneShot)) AddFile(file);
                Sources.SelectedIndex=files.Count==1 ? 0 : files.FindIndex(p=>p.Equals(last,StringComparison.OrdinalIgnoreCase));
                ValidateForm();
            }
            catch (Exception ex) { ValidateForm(); Status.Text=Reason(ex); }
        }
        int AddFile(string path)
        {
            var index=files.FindIndex(p=>p.Equals(path,StringComparison.OrdinalIgnoreCase));
            if (index>=0) return index;
            var time=File.GetLastWriteTime(path);
            var account=Path.GetFileName(Path.GetDirectoryName(path));
            var label=account.Length>=12?"…"+account.Substring(account.Length-4):"存档 "+(files.Count+1);
            files.Add(path);
            return Sources.Items.Add(label+"   ·   "+time.ToString("yyyy/MM/dd HH:mm")+"   ·   "+Path.GetFileName(path));
        }
        void ValidateForm()
        {
            if (blocked || running!=null) return;
            Start.IsEnabled=false;
            if (SourcePath=="")
            {
                Status.Text=files.Count>0?"找到多份存档，请根据目录尾号和保存时间选择。":"没有自动找到存档。请手动选择 DS30000.sl2。";
                return;
            }
            if (folder=="") { Status.Text="请选择独立的本机备份目录。图鉴会记住这个位置。"; return; }
            try
            {
                Backup.Destination(SourcePath,folder);
                Status.Text=OneShot?"等保存图标消失后再点检测。仅复制本次存档。":"游戏已退出。由 Windows 复制，只解析校验过的备份。";
                Start.IsEnabled=true;
            }
            catch(Exception ex) { Status.Text=Reason(ex); }
        }
        void Picked(object sender,SelectionChangedEventArgs e) { ValidateForm(); }
        void BrowseSource(object sender,RoutedEventArgs e)
        {
            if(!CanCopyNow()) return;
            var dialog=new Microsoft.Win32.OpenFileDialog { Title="选择需要检测的存档", Filter="黑暗之魂 III 原版存档 (*.sl2)|*.sl2",
                CheckFileExists=true, Multiselect=false, DereferenceLinks=false, RestoreDirectory=true };
            try
            {
                if(dialog.ShowDialog(this)==true && CanCopyNow())
                {
                    Sources.SelectedIndex=AddFile(Backup.ValidateLocal(dialog.FileName));
                    ValidateForm();
                }
            }
            catch(Exception ex) { Status.Text=Reason(ex); }
        }
        sealed class OwnerHandle : Forms.IWin32Window
        {
            public IntPtr Handle { get; private set; }
            public OwnerHandle(Window window) { Handle=new WindowInteropHelper(window).Handle; }
        }
        void BrowseFolder(object sender,RoutedEventArgs e)
        {
            if(!CanCopyNow()) return;
            try
            {
                using(var chooser=new Forms.FolderBrowserDialog { Description="选择独立的本机备份目录",
                    ShowNewFolderButton=true, SelectedPath=folder })
                {
                    if (chooser.ShowDialog(new OwnerHandle(this))!=Forms.DialogResult.OK || !CanCopyNow()) return;
                    folder=Backup.ValidateLocal(chooser.SelectedPath);
                    Where.Text=folder; Where.ToolTip=folder;
                    ValidateForm();
                }
            }
            catch(Exception ex) { Status.Text=Reason(ex); }
        }
        async void Run(object sender,RoutedEventArgs e)
        {
            if (running!=null) return;
            if (blocked) { CheckGame(); return; }
            if(!CanCopyNow() || SourcePath=="" || folder=="") return;
            string selected=SourcePath;
            bool oneShot=OneShot;
            Choices.IsEnabled=Start.IsEnabled=InGame.IsEnabled=false;
            Back.Content="取消";
            var pending=running=new CancellationTokenSource();
            IProgress<string> progress=new Progress<string>(message=>{
                if (running==pending && !pending.IsCancellationRequested) Status.Text=message;
            });
            try
            {
                var result=await Task.Run(()=>new Scan(selected,folder,pending.Token,progress.Report,oneShot));
                pending.Token.ThrowIfCancellationRequested();
                Guard.Verify(oneShot);
                Result=result;
                try
                {
                    if (!String.Equals(Preferences.LastDirectory(),folder,StringComparison.OrdinalIgnoreCase))
                        Preferences.Remember(folder);
                    Remembered=true;
                }
                catch (Exception) { Remembered=false; } // The verified backup is still valid.
            }
            catch(OperationCanceledException) { Status.Text="已取消检测。已完成的备份仍会保留。"; }
            catch(Exception ex) { Status.Text=Reason(ex); }
            finally
            {
                running=null;
                pending.Dispose();
                Choices.IsEnabled=Start.IsEnabled=Back.IsEnabled=InGame.IsEnabled=true;
                Back.Content="返回";
            }
            if (ending) DialogResult=false;
            else if (Result!=null) DialogResult=true;
            else CanCopyNow();
        }
        internal void EndPreview()
        {
            ending=true;
            if(running!=null) Stop();
            else if(IsVisible) Close();
        }
        void Stop()
        {
            running.Cancel(); Back.IsEnabled=false; Status.Text="正在停止检测…";
        }
        void Cancel(object sender,RoutedEventArgs e)
        {
            if (running!=null) Stop();
            else DialogResult=false;
        }
    }
}
