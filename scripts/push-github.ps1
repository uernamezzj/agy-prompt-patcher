#requires -Version 5.1
<#
    push-github.ps1  --  把本仓库推到 GitHub
    ------------------------------------------------------------------
    由同目录的 推送GitHub.bat 调起，也可以直接右键"使用 PowerShell 运行"。

    配置区只改下面三项。
#>

$Branch  = 'main'
$Remote  = 'origin'
$RepoUrl = ''          # 留空 = 运行时询问。例：https://github.com/<用户名>/<仓库名>.git

# ---------------------------------------------------------------------
#  以下不用改
# ---------------------------------------------------------------------
$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

function Say([string]$text, [string]$color = 'Gray') {
    Write-Host $text -ForegroundColor $color
}
function Fail([string]$text, [int]$code) {
    Say "[X] $text" 'Red'
    exit $code
}
function GitQuiet {
    # 静默执行 git，只返回退出码（不让 stderr 变成 PowerShell 错误记录）
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$GitArgs)
    & git @GitArgs 2>$null | Out-Null
    return $LASTEXITCODE
}

$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

# ---- 1. 仓库检查 -----------------------------------------------------
if ((GitQuiet rev-parse --is-inside-work-tree) -ne 0) { Fail "当前目录不是 git 仓库：$root" 1 }
Say "[1/5] 仓库目录：$root"

# ---- 2. 工作树必须干净 ----------------------------------------------
$dirty = & git status --porcelain 2>$null
if ($dirty) {
    Say '[!] 还有未提交的改动，先提交再推：' 'Yellow'
    & git status --short
    exit 2
}
Say '[2/5] 工作树干净'

# ---- 2b. 分支必须存在 ------------------------------------------------
$branchOk = GitQuiet rev-parse --verify --quiet "refs/heads/$Branch"
if ($branchOk -ne 0) {
    $have = (& git for-each-ref --format='%(refname:short)' refs/heads 2>$null) -join ', '
    Say ''
    Say "[X] 本地没有分支 '$Branch'，现有分支：$have" 'Red'
    Say "    要么把配置区的 `$Branch 改成现有名字，要么先 git branch -m <旧名> $Branch" 'DarkGray'
    exit 6
}

# ---- 3. 仓库地址 -----------------------------------------------------
if ([string]::IsNullOrWhiteSpace($RepoUrl)) {
    $RepoUrl = Read-Host '请输入仓库地址（回车确认）'
}
if ([string]::IsNullOrWhiteSpace($RepoUrl)) { Fail '仓库地址为空' 3 }
$RepoUrl = $RepoUrl.Trim()

$isHttps = $RepoUrl -match '^https://'

# ---- 4. 推送 ---------------------------------------------------------
if (-not $isHttps) {
    Say '[3/5] 检测到 SSH 地址，使用本机密钥'
    GitQuiet remote remove $Remote | Out-Null
    if ((GitQuiet remote add $Remote $RepoUrl) -ne 0) { Fail '添加 remote 失败' 3 }

    Say "[4/5] 推送 $Branch ..."
    $env:GIT_TERMINAL_PROMPT = '0'
    & git push -u $Remote $Branch
    if ($LASTEXITCODE -ne 0) {
        Say '[X] 推送失败。若提示 publickey，先配置 SSH 密钥：' 'Red'
        Say '    ssh-keygen -t ed25519 -C "you@example.com"' 'DarkGray'
        Say '    然后把 ~/.ssh/id_ed25519.pub 贴到 GitHub → Settings → SSH keys' 'DarkGray'
        exit 5
    }
} else {
    $token = $env:GITHUB_TOKEN
    if ([string]::IsNullOrWhiteSpace($token)) {
        Say ''
        Say '请粘贴 Personal Access Token 后回车（输入不回显）。' 'Cyan'
        Say '权限：classic 勾 repo；fine-grained 勾 Contents: Read and write' 'DarkGray'
        $secure = Read-Host 'PAT' -AsSecureString
        $bstr   = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try   { $token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    }
    if ([string]::IsNullOrWhiteSpace($token)) { Fail '没有拿到 token' 4 }

    $authUrl = $RepoUrl -replace '^https://', "https://$token@"

    Say '[3/5] 配置 remote（token 只在本次会话内存里）'
    GitQuiet remote remove $Remote | Out-Null
    if ((GitQuiet remote add $Remote $authUrl) -ne 0) { Fail '添加 remote 失败' 3 }

    Say "[4/5] 推送 $Branch ..."
    $env:GIT_TERMINAL_PROMPT = '0'
    $sw = [Diagnostics.Stopwatch]::StartNew()
    & git push -u $Remote $Branch
    $rc = $LASTEXITCODE
    $sw.Stop()

    # 无论成败，立刻把 token 从 remote 里擦掉
    GitQuiet remote set-url $Remote $RepoUrl | Out-Null
    $authUrl = $null
    $token   = $null

    if ($rc -ne 0) {
        Say "[X] 推送失败，退出码 $rc" 'Red'
        Say "    remote 已恢复为干净地址：$RepoUrl" 'DarkGray'
        Say '    常见原因：token 无效/过期 · 仓库不存在 · 无写权限 · 网络' 'DarkGray'
        exit 5
    }
    Say ("    耗时 {0:N1}s" -f $sw.Elapsed.TotalSeconds) 'DarkGray'
}

# ---- 5. 收尾 ---------------------------------------------------------
$web = $RepoUrl -replace '\.git$', ''
Say ''
Say '[5/5] 完成' 'Green'
& git remote -v
& git log --oneline -3
Say ''
Say "打开：$web" 'Cyan'
Say '注意：分支已设置 upstream，之后直接 git push 即可。' 'DarkGray'
