using System;
using System.Diagnostics;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;

namespace EmberAtlas
{
    // The running farmer exposes only its PID and a one-time request id. The
    // catalog owns the data mapping, which expires even if nobody answers.
    internal static class SwordLink
    {
        const string Link=@"Local\DS3CovenantRouteTool.link.v1";
        const int Size=32768+64;
        [DllImport("user32.dll")] static extern bool AllowSetForegroundWindow(int processId);

        internal static byte[] Request(Character player,DateTime saved,string key)
        {
            if(key!="" && !Offering.All.Any(o=>o.Key==key && key!="spear"))
                throw new ArgumentException("该材料暂无刷取路线。");
            if(player==null) return Encoding.ASCII.GetBytes("show");
            byte[] preview=InventoryPreview.Encode(new[]{player},saved);
            if(preview.Length>32768) throw new InvalidDataException("库存预览过大。");
            return Encoding.ASCII.GetBytes(key+"\n").Concat(preview).ToArray();
        }

        static Process Start()
        {
            string root=Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,@"..\..\.."));
            string folder=Path.Combine(root,@"covenant");
            // A portable installation uses the exact same launcher as a double click.
            // Development builds keep their local Python environment via start.bat.
            string portable=Path.GetFullPath(Path.Combine(root,@"..\.."));
            if(String.Equals(Path.GetFileName(Path.GetDirectoryName(root)), "程序文件", StringComparison.OrdinalIgnoreCase))
            {
                string entry=Path.Combine(portable,"启动誓约胜利之剑.exe");
                if(!File.Exists(entry) || !File.Exists(Path.Combine(folder,"atlas_inbox.py")))
                    throw new IOException("未找到配套的誓约胜利之剑，请完整解压便携包。");
                return Process.Start(new ProcessStartInfo(entry, "--from-atlas")
                    { WorkingDirectory=portable, UseShellExecute=false });
            }
            if(!File.Exists(Path.Combine(folder,"start.bat")) || !File.Exists(Path.Combine(folder,"atlas_inbox.py")))
                throw new IOException("未找到配套的誓约胜利之剑。图鉴仍可单独使用。");
            // Fixed command. No supplied path, character or stock is placed on the command line.
            return Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"cmd.exe"),
                "/d /c start.bat --from-atlas"){ WorkingDirectory=folder, UseShellExecute=false, CreateNoWindow=true });
        }

        internal static int Deliver(byte[] payload,CancellationToken stop,string testChannel=null)
        {
            if(payload==null || payload.Length==0 || payload.Length>Size-8) throw new InvalidDataException();
            string channel=testChannel??Link;
            var clock=Stopwatch.StartNew();
            Process launcher=null;
            try
            {
                while(clock.ElapsedMilliseconds<16000)
                {
                    stop.ThrowIfCancellationRequested();
                    MemoryMappedFile file;
                    try { file=MemoryMappedFile.OpenExisting(channel,MemoryMappedFileRights.ReadWrite); }
                    catch(FileNotFoundException)
                    {
                        if(testChannel!=null) throw;
                        if(launcher==null) launcher=Start();
                        else if(!launcher.HasExited)
                        {
                            // The portable launcher owns any open confirmation/slow-start dialog.
                            // The response budget starts when it hands off the interactive page.
                            if(launcher.StartInfo.FileName.EndsWith(".exe",StringComparison.OrdinalIgnoreCase)
                                && !launcher.StartInfo.CreateNoWindow) clock.Restart();
                        }
                        else if(launcher.ExitCode==12) return 6;
                        else if(launcher.ExitCode==13) return 7;
                        else if(launcher.ExitCode==14)
                        {
                            Mutex starting;
                            if(Mutex.TryOpenExisting(@"Local\DS3Covenant.Route.Starting",out starting))
                            {
                                starting.Dispose();
                                clock.Restart();
                            }
                        }
                        else if(launcher.ExitCode!=0)
                            throw new IOException("请在便携包根目录运行「启动检查（无法启动时使用）」。如仍有问题，请查看程序文件\\apps\\covenant\\data\\startup.log。源码版请先运行 setup.bat。");
                        Thread.Sleep(90);
                        continue;
                    }
                    using(file)
                    using(var box=file.CreateViewAccessor(0,24))
                    {
                        int pid=box.ReadInt32(0);
                        if(pid<=0) { Thread.Sleep(40); continue; }
                        if(testChannel==null) AllowSetForegroundWindow(pid);
                        if(box.ReadByte(4)!=0) return 3;
                        var id=Guid.NewGuid().ToByteArray();
                        string name=channel+"."+BitConverter.ToString(id).Replace("-","").ToLowerInvariant();
                        var acl=new MemoryMappedFileSecurity();
                        using(var account=WindowsIdentity.GetCurrent())
                            acl.AddAccessRule(new AccessRule<MemoryMappedFileRights>(account.User,
                                MemoryMappedFileRights.FullControl,AccessControlType.Allow));
                        using(var packet=MemoryMappedFile.CreateNew(name,Size,MemoryMappedFileAccess.ReadWrite,
                            MemoryMappedFileOptions.None,acl,HandleInheritability.None))
                        using(var data=packet.CreateViewAccessor())
                        {
                            data.Write(4,payload.Length);
                            data.WriteArray(8,payload,0,payload.Length);
                            data.Write(0,1);
                            box.WriteArray(8,id,0,id.Length);
                            Thread.MemoryBarrier();
                            box.Write(4,(byte)1);
                            try
                            {
                                clock.Restart();
                                while(clock.ElapsedMilliseconds<4000)
                                {
                                    stop.ThrowIfCancellationRequested();
                                    int code=data.ReadInt32(0);
                                    if(code!=1) return code;
                                    Thread.Sleep(25);
                                }
                            }
                            finally
                            {
                                var current=new byte[16];
                                box.ReadArray(8,current,0,16);
                                if(current.SequenceEqual(id)) box.Write(4,(byte)0);
                                data.WriteArray(8,new byte[payload.Length],0,payload.Length);
                            }
                            break;
                        }
                    }
                }
                throw new IOException("未收到刷取工具的响应。请检查窗口，旧版本请先正常退出。");
            }
            finally { launcher?.Dispose(); Array.Clear(payload,0,payload.Length); }
        }
    }
}
