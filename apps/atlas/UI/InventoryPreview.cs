using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text;
using System.Globalization;
using System.Web.Script.Serialization;
using System.Windows;
using System.Threading.Tasks;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace EmberAtlas
{
    // One response to the parent's anonymous output pipe. No command line
    // paths, no server, no save bytes and no intermediate JSON on disk.
    internal static class InventoryPreview
    {
        [DllImport("kernel32.dll")] static extern IntPtr GetStdHandle(int handle);
        [DllImport("kernel32.dll")] static extern uint GetFileType(IntPtr handle);

        internal static byte[] Encode(IEnumerable<Character> players,DateTime saved)
        {
            var catalog=new Catalog();
            var report=new {
                version=1,
                saved=saved.ToString("yyyy-MM-dd HH:mm:ss",CultureInfo.InvariantCulture),
                players=players.Select(c=>new {
                    slot=c.Index+1,label=c.Label,
                    rows=Stock.For(c,catalog).Where(x=>x.TotalRequired>0).ToDictionary(x=>x.Offer.Key,x=>new {
                        bag=x.Bag,box=x.Box,done=x.OwnedRequired,total=x.TotalRequired,needed=x.Needed
                    })
                }).ToArray()
            };
            return Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(report));
        }

        internal static void Publish(byte[] bytes)
        {
            var handle=GetStdHandle(-11); // STD_OUTPUT_HANDLE
            if (GetFileType(handle)!=3 || bytes.Length>32768) throw new IOException("需要主程序的匿名管道。");
            using (var output=new FileStream(new SafeFileHandle(handle,false),FileAccess.Write))
            {
                output.Write(bytes,0,bytes.Length);
                output.Flush();
            }
        }

        internal static int Run()
        {
            IntPtr parent=GetStdHandle(-10);
            if (GetFileType(GetStdHandle(-11))!=3 || GetFileType(parent)!=3) return 2;
            try
            {
                var app=new Application { ShutdownMode=ShutdownMode.OnExplicitShutdown };
                var picker=new ScanWindow("") { WindowStartupLocation=WindowStartupLocation.CenterScreen,
                    Topmost=true,ShowInTaskbar=true,Title="核对誓约库存  ·  全收集图鉴" };
                picker.Loaded+=(s,e)=>Task.Run(()=>{
                    try
                    {
                        using (var pipe=new FileStream(new SafeFileHandle(parent,false),FileAccess.Read))
                            pipe.ReadByte();
                    }
                    catch(IOException) { }
                    if(!picker.Dispatcher.HasShutdownStarted)
                        picker.Dispatcher.BeginInvoke(new Action(picker.EndPreview));
                });
                bool accepted=picker.ShowDialog()==true;
                if (accepted) Publish(Encode(picker.Result.Players,picker.Result.SavedAt));
                app.Shutdown();
                return accepted?0:3;
            }
            catch(Exception) { return 1; }
        }
    }
}
