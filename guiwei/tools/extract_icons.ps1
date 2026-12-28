param(
    [Parameter(Mandatory = $true)][string]$Manifest
)

# Guiwei native app icon helper.
# Reads a UTF-8 manifest: { "items": [ { "key": "...", "path": "...", "kind": "image|shortcut|app|doc|folder|archive|file", "out": "..." } ] }
# Source files are only read. Output is one 144x144 transparent PNG per item.

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing

$csharp = @'
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;

public static class GuiweiIconReader
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct SHFILEINFO
    {
        public IntPtr hIcon;
        public int iIcon;
        public uint dwAttributes;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
        public string szDisplayName;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 80)]
        public string szTypeName;
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, EntryPoint = "SHGetFileInfoW")]
    private static extern IntPtr SHGetFileInfo(string pszPath, uint dwFileAttributes, ref SHFILEINFO psfi, uint cbFileInfo, uint uFlags);

    [DllImport("shell32.dll")]
    private static extern int SHGetImageList(int iImageList, ref Guid riid, out IImageList ppv);

    [DllImport("user32.dll")]
    private static extern bool DestroyIcon(IntPtr hIcon);

    [ComImport, Guid("46EB5926-582E-4017-9FDF-E8998DAA0950"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IImageList
    {
        [PreserveSig] int Add(IntPtr hbmImage, IntPtr hbmMask, out int pi);
        [PreserveSig] int ReplaceIcon(int i, IntPtr hicon, out int pi);
        [PreserveSig] int SetOverlayImage(int iImage, int iOverlay);
        [PreserveSig] int Replace(int i, IntPtr hbmImage, IntPtr hbmMask);
        [PreserveSig] int AddMasked(IntPtr hbmImage, int crMask, out int pi);
        [PreserveSig] int Draw(IntPtr pimldp);
        [PreserveSig] int Remove(int i);
        [PreserveSig] int GetIcon(int i, int flags, out IntPtr picon);
    }

    private static void SaveBitmap(Bitmap bmp, string outPng, int size)
    {
        string tmp = outPng + ".tmp";
        // Some apps put a tiny 16/32px icon in the top-left of a 256px canvas.
        int minX = bmp.Width, minY = bmp.Height, maxX = -1, maxY = -1;
        for (int y = 0; y < bmp.Height; y++)
        {
            for (int x = 0; x < bmp.Width; x++)
            {
                if (bmp.GetPixel(x, y).A > 10)
                {
                    if (x < minX) minX = x;
                    if (x > maxX) maxX = x;
                    if (y < minY) minY = y;
                    if (y > maxY) maxY = y;
                }
            }
        }
        int bx = 0, by = 0, bw = bmp.Width, bh = bmp.Height;
        if (maxX >= 0) { bx = minX; by = minY; bw = maxX - minX + 1; bh = maxY - minY + 1; }
        bool tiny = Math.Max(bw, bh) < 0.58 * Math.Max(bmp.Width, bmp.Height);
        using (Bitmap canvas = new Bitmap(size, size, PixelFormat.Format32bppArgb))
        using (Graphics g = Graphics.FromImage(canvas))
        {
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.SmoothingMode = SmoothingMode.HighQuality;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.CompositingQuality = CompositingQuality.HighQuality;
            g.Clear(Color.Transparent);
            if (tiny)
            {
                float scale = Math.Min((float)size / bw, (float)size / bh);
                int dw = (int)Math.Round(bw * scale);
                int dh = (int)Math.Round(bh * scale);
                g.DrawImage(bmp, new Rectangle((size - dw) / 2, (size - dh) / 2, dw, dh), bx, by, bw, bh, GraphicsUnit.Pixel);
            }
            else
            {
                g.DrawImage(bmp, new Rectangle(0, 0, size, size));
            }
            canvas.Save(tmp, ImageFormat.Png);
        }
        if (File.Exists(outPng)) File.Delete(outPng);
        File.Move(tmp, outPng);
    }

    public static bool SaveShellIcon(string path, string outPng, int size)
    {
        SHFILEINFO shfi = new SHFILEINFO();
        uint cb = (uint)Marshal.SizeOf(typeof(SHFILEINFO));
        IntPtr res = SHGetFileInfo(path, 0, ref shfi, cb, 0x4000);
        if (res == IntPtr.Zero) return false;
        int index = shfi.iIcon;
        IntPtr hIcon = IntPtr.Zero;
        int[] lists = new int[] { 4, 2, 0 };
        foreach (int listKind in lists)
        {
            Guid iid = new Guid("46EB5926-582E-4017-9FDF-E8998DAA0950");
            IImageList list = null;
            try
            {
                int hr = SHGetImageList(listKind, ref iid, out list);
                if (hr == 0 && list != null)
                {
                    int got = list.GetIcon(index, 1, out hIcon);
                    if (got == 0 && hIcon != IntPtr.Zero) break;
                    hIcon = IntPtr.Zero;
                }
            }
            catch { hIcon = IntPtr.Zero; }
        }
        if (hIcon == IntPtr.Zero)
        {
            SHFILEINFO fallback = new SHFILEINFO();
            SHGetFileInfo(path, 0, ref fallback, cb, 0x100);
            hIcon = fallback.hIcon;
        }
        if (hIcon == IntPtr.Zero) return false;
        try
        {
            using (Icon icon = Icon.FromHandle(hIcon))
            using (Bitmap bmp = icon.ToBitmap())
            {
                SaveBitmap(bmp, outPng, size);
            }
            return true;
        }
        finally
        {
            DestroyIcon(hIcon);
        }
    }

    public static bool SaveThumbnail(string path, string outPng, int size)
    {
        using (FileStream fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
        using (Image img = Image.FromStream(fs, true, true))
        {
            int side = Math.Min(img.Width, img.Height);
            int sx = (img.Width - side) / 2;
            int sy = (img.Height - side) / 2;
            using (Bitmap canvas = new Bitmap(size, size, PixelFormat.Format32bppArgb))
            using (Graphics g = Graphics.FromImage(canvas))
            {
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.SmoothingMode = SmoothingMode.HighQuality;
                g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                g.CompositingQuality = CompositingQuality.HighQuality;
                g.Clear(Color.Transparent);
                using (ImageAttributes attrs = new ImageAttributes())
                {
                    attrs.SetWrapMode(WrapMode.TileFlipXY);
                    g.DrawImage(img, new Rectangle(0, 0, size, size), sx, sy, side, side, GraphicsUnit.Pixel, attrs);
                }
                string tmp = outPng + ".tmp";
                canvas.Save(tmp, ImageFormat.Png);
                if (File.Exists(outPng)) File.Delete(outPng);
                File.Move(tmp, outPng);
            }
            return true;
        }
    }
}
'@

Add-Type -TypeDefinition $csharp -ReferencedAssemblies System.Drawing

$doc = Get-Content -LiteralPath $Manifest -Raw -Encoding UTF8 | ConvertFrom-Json
$ok = 0
$failed = 0
foreach ($item in $doc.items) {
    try {
        $out = [string]$item.out
        $dir = Split-Path -Parent $out
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
        if (Test-Path -LiteralPath $out) { $ok++; continue }
        $done = $false
        if ([string]$item.kind -eq 'image') {
            try { $done = [GuiweiIconReader]::SaveThumbnail([string]$item.path, $out, 144) } catch { $done = $false }
        }
        if (-not $done) {
            $done = [GuiweiIconReader]::SaveShellIcon([string]$item.path, $out, 144)
        }
        if ($done -and (Test-Path -LiteralPath $out)) { $ok++ } else { $failed++; Write-Output ("FAIL " + $item.key) }
    }
    catch {
        $failed++
        Write-Output ("ERROR " + $item.key + " :: " + $_.Exception.Message)
    }
}
Write-Output ("DONE ok=" + $ok + " failed=" + $failed)
if ($failed -gt 0 -and $ok -eq 0) { exit 2 }
