#Requires -Version 5.1
<#
.SYNOPSIS
    Дамп .NET-API KeyAssort.exe через рефлексию (для open-source клона).

.DESCRIPTION
    Грузит сборку только на чтение через [Reflection.Assembly]::LoadFrom,
    обходит все типы/члены и пишет:

        docs/dotnet-types.json  - сырой machine-readable дамп
        docs/dotnet-dump.txt    - читаемый промежуточный дамп

    Рефлексия даёт только сигнатуры и метаданные. Тела методов (IL) НЕ читаются.

    ФАЙЛ ОБЯЗАН БЫТЬ UTF-8 С BOM: PowerShell 5.1 читает UTF-8 без BOM как ANSI
    и ломает кириллицу в комментариях/строках.

.PARAMETER AssemblyPath
    Путь к KeyAssort.exe. По умолчанию - ClickOnce-кэш установленной копии.

.PARAMETER OutDir
    Куда писать результаты. По умолчанию <repo>/docs.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\dump_dotnet_api.ps1
#>
[CmdletBinding()]
param(
    [string]$AssemblyPath = 'C:\Users\Admin\AppData\Local\Apps\2.0\9KABTRDG.10A\V8TL57PB.OXZ\keya..tion_5760b4ae34c99e68_0003.0002_360f969531d4fa7c\KeyAssort.exe',
    [string]$OutDir = '',
    [string]$JsonFileName = 'dotnet-types.json',
    [string]$TextFileName = 'dotnet-dump.txt',
    [int]$MaxAttributeText = 300,
    [int]$MaxConstText = 400,
    [switch]$Quiet
)

$ErrorActionPreference = 'Continue'

# ----------------------------------------------------------------------------
# пути
# ----------------------------------------------------------------------------
if ([string]::IsNullOrWhiteSpace($OutDir)) {
    if ($PSScriptRoot) {
        $repoRoot = Split-Path -Parent $PSScriptRoot
    } else {
        $repoRoot = (Get-Location).Path
    }
    $OutDir = Join-Path $repoRoot 'docs'
}

if (-not (Test-Path -LiteralPath $OutDir)) {
    [void](New-Item -ItemType Directory -Path $OutDir -Force)
}

$AssemblyPath = [System.IO.Path]::GetFullPath($AssemblyPath)
if (-not (Test-Path -LiteralPath $AssemblyPath)) {
    throw "Сборка не найдена: $AssemblyPath"
}

$jsonPath = Join-Path $OutDir $JsonFileName
$textPath = Join-Path $OutDir $TextFileName
$appDir   = Split-Path -Parent $AssemblyPath

function Write-Log {
    param([string]$Message)
    if (-not $Quiet) { Write-Host $Message }
}

# ----------------------------------------------------------------------------
# JSON-эмиссия (ручная: ConvertTo-Json в PS 5.1 ломает одиночные массивы
# и не держит порядок ключей)
# ----------------------------------------------------------------------------
$script:ControlCharRegex = [regex]'[\x00-\x1F]'

function ConvertTo-JsonString {
    param([string]$Value)
    if ($null -eq $Value) { return 'null' }
    $r = $Value.Replace('\', '\\').Replace('"', '\"').Replace("`r", '\r').Replace("`n", '\n').Replace("`t", '\t')
    if ($script:ControlCharRegex.IsMatch($r)) {
        $evaluator = [System.Text.RegularExpressions.MatchEvaluator]{
            param($m)
            return ('\u{0:x4}' -f [int][char]$m.Value)
        }
        $r = $script:ControlCharRegex.Replace($r, $evaluator)
    }
    return '"' + $r + '"'
}

function ConvertTo-JsonValue {
    param($Value)
    if ($null -eq $Value) { return 'null' }
    if ($Value -is [string]) { return (ConvertTo-JsonString $Value) }
    if ($Value -is [bool]) { if ($Value) { return 'true' } else { return 'false' } }
    if ($Value -is [int] -or $Value -is [long] -or $Value -is [int16] -or $Value -is [byte]) {
        return ([string]$Value)
    }
    if ($Value -is [double] -or $Value -is [single]) {
        return ([double]$Value).ToString('R', [System.Globalization.CultureInfo]::InvariantCulture)
    }
    if ($Value -is [System.Collections.IDictionary]) {
        $parts = New-Object System.Collections.Generic.List[string]
        foreach ($k in $Value.Keys) {
            $parts.Add((ConvertTo-JsonString ([string]$k)) + ':' + (ConvertTo-JsonValue $Value[$k]))
        }
        return '{' + ($parts -join ',') + '}'
    }
    if ($Value -is [System.Collections.IEnumerable]) {
        $parts = New-Object System.Collections.Generic.List[string]
        foreach ($item in $Value) { $parts.Add((ConvertTo-JsonValue $item)) }
        return '[' + ($parts -join ',') + ']'
    }
    return (ConvertTo-JsonString ([string]$Value))
}

function Limit-Text {
    param([string]$Value, [int]$Max = 300)
    if ($null -eq $Value) { return $null }
    if ($Max -le 0 -or $Value.Length -le $Max) { return $Value }
    return $Value.Substring(0, $Max) + '...'
}

# ----------------------------------------------------------------------------
# форматирование типов/членов
# ----------------------------------------------------------------------------
function Format-TypeName {
    param($Type)
    if ($null -eq $Type) { return $null }
    try {
        if ($Type.IsByRef) { return (Format-TypeName $Type.GetElementType()) + '&' }
        if ($Type.IsPointer) { return (Format-TypeName $Type.GetElementType()) + '*' }
        if ($Type.IsArray) {
            $elem = Format-TypeName $Type.GetElementType()
            $rank = $Type.GetArrayRank()
            if ($rank -le 1) { return $elem + '[]' }
            return $elem + '[' + (',' * ($rank - 1)) + ']'
        }
        if ($Type.IsGenericParameter) { return $Type.Name }
        if ($Type.IsGenericType) {
            $def = $Type.GetGenericTypeDefinition()
            $baseName = $def.FullName
            if ($null -eq $baseName) { $baseName = $def.Name }
            $baseName = $baseName -replace '`\d+', ''
            $argNames = @()
            foreach ($ga in $Type.GetGenericArguments()) { $argNames += (Format-TypeName $ga) }
            return $baseName + '<' + ($argNames -join ', ') + '>'
        }
        if ($Type.FullName) { return $Type.FullName }
        return $Type.Name
    } catch {
        try { return $Type.Name } catch { return '<unknown>' }
    }
}

function Get-TypeKind {
    param($Type)
    try {
        if ($Type.IsEnum) { return 'enum' }
        if ($Type.IsInterface) { return 'interface' }
        if ($Type.IsValueType) { return 'struct' }
        $bt = $null
        try { $bt = $Type.BaseType } catch { $bt = $null }
        if ($null -ne $bt -and $bt.FullName -eq 'System.MulticastDelegate') { return 'delegate' }
        return 'class'
    } catch {
        return 'unknown'
    }
}

function Get-MethodVisibility {
    param($Member)
    try {
        if ($Member.IsPublic) { return 'public' }
        if ($Member.IsFamilyOrAssembly) { return 'protected internal' }
        if ($Member.IsFamily) { return 'protected' }
        if ($Member.IsAssembly) { return 'internal' }
        if ($Member.IsFamilyAndAssembly) { return 'private protected' }
        if ($Member.IsPrivate) { return 'private' }
    } catch { }
    return 'unknown'
}

function Get-FieldVisibility {
    param($Field)
    try {
        if ($Field.IsPublic) { return 'public' }
        if ($Field.IsFamilyOrAssembly) { return 'protected internal' }
        if ($Field.IsFamily) { return 'protected' }
        if ($Field.IsAssembly) { return 'internal' }
        if ($Field.IsFamilyAndAssembly) { return 'private protected' }
        if ($Field.IsPrivate) { return 'private' }
    } catch { }
    return 'unknown'
}

$script:NoiseAttributes = @(
    'System.Runtime.CompilerServices.CompilerGeneratedAttribute',
    'System.Diagnostics.DebuggerNonUserCodeAttribute',
    'System.Diagnostics.DebuggerStepThroughAttribute',
    'System.Diagnostics.DebuggerHiddenAttribute',
    'System.Diagnostics.DebuggerBrowsableAttribute',
    'System.CodeDom.Compiler.GeneratedCodeAttribute',
    'System.ComponentModel.EditorBrowsableAttribute',
    'System.Runtime.CompilerServices.SpecialNameAttribute',
    'System.Runtime.CompilerServices.ExtensionAttribute'
)

function Format-AttributeArgument {
    param($TypedValue)
    try {
        $v = $TypedValue.Value
        if ($null -eq $v) { return 'null' }
        if ($v -is [System.Type]) { return 'typeof(' + (Format-TypeName $v) + ')' }
        if ($v -is [string]) { return '"' + (Limit-Text $v $MaxAttributeText) + '"' }
        if ($v -is [bool]) { if ($v) { return 'true' } else { return 'false' } }
        if ($TypedValue.ArgumentType -and $TypedValue.ArgumentType.IsEnum) {
            return $TypedValue.ArgumentType.Name + '.' + [string]$v
        }
        if (($v -is [System.Collections.IEnumerable]) -and (-not ($v -is [string]))) {
            $items = @()
            foreach ($i in $v) { $items += (Format-AttributeArgument $i) }
            return '[' + ($items -join ', ') + ']'
        }
        return [string]$v
    } catch {
        return '<?>'
    }
}

function Get-AttributeList {
    param($Provider, [switch]$WithArguments, [switch]$KeepNoise)
    $result = New-Object System.Collections.Generic.List[string]
    # CustomAttributeData: не инстанцирует атрибуты (не падает на отсутствующих
    # зависимостях) и отдаёт аргументы конструктора.
    $dataList = $null
    try {
        $dataList = $Provider.GetCustomAttributesData()
    } catch {
        $result.Add('!attribute-load-error: ' + (Limit-Text $_.Exception.Message 200))
        return $result.ToArray()
    }
    foreach ($data in $dataList) {
        try {
            $attrType = $null
            try { $attrType = $data.AttributeType } catch { $attrType = $null }
            $name = $null
            if ($null -ne $attrType) { $name = $attrType.FullName }
            if ([string]::IsNullOrEmpty($name)) { $name = '<unresolved-attribute>' }
            if (-not $KeepNoise -and ($script:NoiseAttributes -contains $name)) { continue }
            if ($WithArguments) {
                $argTexts = @()
                try {
                    foreach ($ca in $data.ConstructorArguments) { $argTexts += (Format-AttributeArgument $ca) }
                } catch { }
                try {
                    foreach ($na in $data.NamedArguments) {
                        $argTexts += ($na.MemberName + '=' + (Format-AttributeArgument $na.TypedValue))
                    }
                } catch { }
                if ($argTexts.Count -gt 0) {
                    $name = $name + '(' + (Limit-Text ($argTexts -join ', ') $MaxAttributeText) + ')'
                }
            }
            $result.Add($name)
        } catch {
            $result.Add('!attribute-error')
        }
    }
    return $result.ToArray()
}

function Get-DllImportRecord {
    param($Method)
    $rec = $null
    try {
        if (($Method.Attributes -band [System.Reflection.MethodAttributes]::PinvokeImpl) -eq 0) { return $null }
    } catch { return $null }
    try {
        $attr = $null
        foreach ($a in $Method.GetCustomAttributes([System.Runtime.InteropServices.DllImportAttribute], $false)) { $attr = $a }
        if ($null -ne $attr) {
            $rec = [ordered]@{}
            $rec['module'] = $attr.Value
            $rec['entryPoint'] = $attr.EntryPoint
            $rec['charSet'] = [string]$attr.CharSet
            $rec['callingConvention'] = [string]$attr.CallingConvention
            $rec['exactSpelling'] = $attr.ExactSpelling
            $rec['setLastError'] = $attr.SetLastError
        } else {
            $rec = [ordered]@{ 'module' = '<unknown>'; 'entryPoint' = $null }
        }
    } catch {
        $rec = [ordered]@{ 'module' = '<error: ' + (Limit-Text $_.Exception.Message 120) + '>'; 'entryPoint' = $null }
    }
    return $rec
}

function Get-ConstantText {
    param($Provider)
    try {
        if ($Provider -is [System.Reflection.ParameterInfo]) {
            $raw = $Provider.RawDefaultValue
        } else {
            $raw = $Provider.GetRawConstantValue()
        }
        if ($raw -is [System.DBNull]) { return 'null' }
        if ($raw -is [System.Reflection.Missing]) { return 'null' }
        if ($null -eq $raw) { return 'null' }
        if ($raw -is [string]) { return '"""' + (Limit-Text $raw $MaxConstText) + '"""' }
        if ($raw -is [bool]) { if ($raw) { return 'true' } else { return 'false' } }
        if ($raw -is [System.Array]) { return '[' + (($raw | ForEach-Object { [string]$_ }) -join ', ') + ']' }
        return [string]$raw
    } catch {
        return $null
    }
}

function New-ParameterRecord {
    param($Param)
    $rec = [ordered]@{}
    $rec['name'] = $Param.Name
    $rec['type'] = (Format-TypeName $Param.ParameterType)
    $rec['isOut'] = $Param.IsOut
    $rec['isOptional'] = $Param.IsOptional
    $rec['isParams'] = $false
    try {
        foreach ($a in $Param.GetCustomAttributes($false)) {
            if ($a.GetType().FullName -eq 'System.ParamArrayAttribute') { $rec['isParams'] = $true }
        }
    } catch { }
    if ($Param.IsOptional) {
        try { $rec['default'] = (Get-ConstantText $Param) } catch { $rec['default'] = $null }
    }
    return $rec
}

function New-MethodRecord {
    param($Method, [switch]$IsConstructor)
    $rec = [ordered]@{}
    $rec['name'] = $Method.Name
    $rec['visibility'] = (Get-MethodVisibility $Method)
    $rec['isConstructor'] = [bool]$IsConstructor
    $rec['isStatic'] = $Method.IsStatic
    $rec['isVirtual'] = $Method.IsVirtual
    $rec['isAbstract'] = $Method.IsAbstract
    $rec['isFinal'] = $Method.IsFinal
    $rec['isSpecialName'] = $Method.IsSpecialName
    $rec['isGeneric'] = $Method.IsGenericMethod
    $rec['returnType'] = (Format-TypeName $Method.ReturnType)
    $genParams = @()
    if ($Method.IsGenericMethod) {
        foreach ($gp in $Method.GetGenericArguments()) { $genParams += $gp.Name }
    }
    $rec['genericParameters'] = $genParams
    $params = @()
    try {
        foreach ($p in $Method.GetParameters()) { $params += (New-ParameterRecord $p) }
    } catch { }
    $rec['parameters'] = $params
    $rec['dllImport'] = (Get-DllImportRecord $Method)
    $rec['attributes'] = @(Get-AttributeList -Provider $Method)
    $ilSize = $null
    try {
        $body = $Method.GetMethodBody()
        if ($null -ne $body) { $ilSize = $body.GetILAsByteArray().Length }
    } catch { }
    $rec['ilSize'] = $ilSize
    return $rec
}

function New-PropertyRecord {
    param($Property)
    $rec = [ordered]@{}
    $rec['name'] = $Property.Name
    $rec['type'] = (Format-TypeName $Property.PropertyType)
    $getter = $null
    $setter = $null
    try { $getter = $Property.GetGetMethod($true) } catch { }
    try { $setter = $Property.GetSetMethod($true) } catch { }
    $rec['hasGetter'] = ($null -ne $getter)
    $rec['hasSetter'] = ($null -ne $setter)
    $rec['getterVisibility'] = if ($null -ne $getter) { Get-MethodVisibility $getter } else { $null }
    $rec['setterVisibility'] = if ($null -ne $setter) { Get-MethodVisibility $setter } else { $null }
    $rec['isStatic'] = ($null -ne $getter -and $getter.IsStatic) -or ($null -ne $setter -and $setter.IsStatic)
    $indexParams = @()
    try {
        foreach ($p in $Property.GetIndexParameters()) { $indexParams += (New-ParameterRecord $p) }
    } catch { }
    $rec['indexParameters'] = $indexParams
    $rec['attributes'] = @(Get-AttributeList -Provider $Property)
    return $rec
}

function New-FieldRecord {
    param($Field)
    $rec = [ordered]@{}
    $rec['name'] = $Field.Name
    $rec['type'] = (Format-TypeName $Field.FieldType)
    $rec['visibility'] = (Get-FieldVisibility $Field)
    $rec['isStatic'] = $Field.IsStatic
    $rec['isLiteral'] = $Field.IsLiteral
    $rec['isInitOnly'] = $Field.IsInitOnly
    $rec['isConst'] = $Field.IsLiteral
    $rec['constantValue'] = $null
    if ($Field.IsLiteral) { $rec['constantValue'] = (Get-ConstantText $Field) }
    $rec['attributes'] = @(Get-AttributeList -Provider $Field)
    return $rec
}

function New-EventRecord {
    param($Event)
    $rec = [ordered]@{}
    $rec['name'] = $Event.Name
    $rec['handlerType'] = (Format-TypeName $Event.EventHandlerType)
    $adder = $null
    $remover = $null
    try { $adder = $Event.GetAddMethod($true) } catch { }
    try { $remover = $Event.GetRemoveMethod($true) } catch { }
    $rec['addVisibility'] = if ($null -ne $adder) { Get-MethodVisibility $adder } else { $null }
    $rec['removeVisibility'] = if ($null -ne $remover) { Get-MethodVisibility $remover } else { $null }
    $rec['isStatic'] = ($null -ne $adder -and $adder.IsStatic)
    $rec['attributes'] = @(Get-AttributeList -Provider $Event)
    return $rec
}

function New-TypeRecord {
    param($Type)
    $rec = [ordered]@{}
    $rec['fullName'] = $Type.FullName
    $rec['name'] = $Type.Name
    $rec['namespace'] = $Type.Namespace
    $rec['declaringType'] = if ($Type.DeclaringType) { $Type.DeclaringType.FullName } else { $null }
    $rec['kind'] = (Get-TypeKind $Type)
    $rec['visibility'] = if ($Type.IsPublic) { 'public' } elseif ($Type.IsNestedPublic) { 'public (nested)' } elseif ($Type.IsNestedPrivate) { 'private (nested)' } elseif ($Type.IsNotPublic) { 'internal' } else { 'unknown' }
    $modifiers = @()
    if ($Type.IsAbstract -and $Type.IsSealed -and -not $Type.IsInterface) { $modifiers += 'static' }
    elseif ($Type.IsAbstract -and -not $Type.IsInterface) { $modifiers += 'abstract' }
    if ($Type.IsSealed -and -not $Type.IsValueType -and -not $Type.IsEnum) { $modifiers += 'sealed' }
    if ($Type.IsSerializable) { $modifiers += 'serializable' }
    $rec['modifiers'] = $modifiers
    $rec['isNested'] = $Type.IsNested
    $rec['isPublic'] = $Type.IsPublic
    $rec['isSerializable'] = $Type.IsSerializable
    $rec['typeAttributesRaw'] = [string]$Type.Attributes
    $baseName = $null
    try { if ($Type.BaseType) { $baseName = (Format-TypeName $Type.BaseType) } } catch { }
    $rec['baseType'] = $baseName
    $ifaces = @()
    try {
        foreach ($i in $Type.GetInterfaces()) { $ifaces += (Format-TypeName $i) }
    } catch { }
    $rec['interfaces'] = $ifaces
    $genParams = @()
    if ($Type.IsGenericType) {
        try { foreach ($gp in $Type.GetGenericArguments()) { $genParams += $gp.Name } } catch { }
    }
    $rec['genericParameters'] = $genParams
    $rec['attributes'] = @(Get-AttributeList -Provider $Type -WithArguments)
    $isCompilerGenerated = $false
    foreach ($a in $rec['attributes']) {
        if ($a -like 'System.Runtime.CompilerServices.CompilerGeneratedAttribute*') { $isCompilerGenerated = $true }
    }
    $rec['compilerGenerated'] = $isCompilerGenerated

    $rec['enumUnderlyingType'] = $null
    $rec['enumValues'] = @()
    if ($Type.IsEnum) {
        try { $rec['enumUnderlyingType'] = (Format-TypeName ([System.Enum]::GetUnderlyingType($Type))) } catch { }
        $values = @()
        try {
            foreach ($f in $Type.GetFields([System.Reflection.BindingFlags]'Public,Static')) {
                $entry = [ordered]@{}
                $entry['name'] = $f.Name
                $entry['value'] = (Get-ConstantText $f)
                $values += $entry
            }
        } catch { }
        $rec['enumValues'] = $values
    }

    $flags = [System.Reflection.BindingFlags]'Public,NonPublic,Static,Instance,DeclaredOnly'
    $ctors = @()
    try { foreach ($c in $Type.GetConstructors($flags)) { $ctors += (New-MethodRecord -Method $c -IsConstructor) } } catch { }
    $rec['constructors'] = $ctors
    $methods = @()
    try { foreach ($m in $Type.GetMethods($flags)) { $methods += (New-MethodRecord -Method $m) } } catch { }
    $rec['methods'] = $methods
    $props = @()
    try { foreach ($p in $Type.GetProperties($flags)) { $props += (New-PropertyRecord $p) } } catch { }
    $rec['properties'] = $props
    $fields = @()
    try { foreach ($f in $Type.GetFields($flags)) { $fields += (New-FieldRecord $f) } } catch { }
    $rec['fields'] = $fields
    $events = @()
    try { foreach ($e in $Type.GetEvents($flags)) { $events += (New-EventRecord $e) } } catch { }
    $rec['events'] = $events
    $nested = @()
    try { foreach ($n in $Type.GetNestedTypes([System.Reflection.BindingFlags]'Public,NonPublic')) { $nested += $n.FullName } } catch { }
    $rec['nestedTypes'] = $nested
    return $rec
}

# ----------------------------------------------------------------------------
# читаемый текст
# ----------------------------------------------------------------------------
function Format-ParameterText {
    param($Param)
    $text = $Param['type'] + ' ' + $Param['name']
    if ($Param['isParams']) { $text = 'params ' + $text }
    if ($Param['isOut']) { $text = 'out ' + $text }
    if ($Param['isOptional'] -and $Param.Contains('default') -and $null -ne $Param['default']) {
        $text = $text + ' = ' + $Param['default']
    }
    return $text
}

function Format-MethodText {
    param($Method, [string]$Indent = '    ')
    $mods = @()
    if ($Method['isStatic']) { $mods += 'static' }
    if ($Method['isAbstract']) { $mods += 'abstract' }
    elseif ($Method['isVirtual'] -and -not $Method['isFinal']) { $mods += 'virtual' }
    elseif ($Method['isVirtual'] -and $Method['isFinal']) { $mods += 'sealed-override' }
    if ($Method['isSpecialName']) { $mods += 'specialname' }
    $gen = ''
    if ($Method['genericParameters'].Count -gt 0) { $gen = '<' + ($Method['genericParameters'] -join ', ') + '>' }
    $paramTexts = @()
    foreach ($p in $Method['parameters']) { $paramTexts += (Format-ParameterText $p) }
    $line = $Indent + $Method['visibility'] + ' ' + ($mods -join ' ') + ' ' + $Method['returnType'] + ' ' + $Method['name'] + $gen + '(' + ($paramTexts -join ', ') + ')'
    if ($Method['ilSize'] -ne $null) { $line += '  [il=' + $Method['ilSize'] + ']' }
    if ($Method['dllImport']) {
        $line += '  [DllImport("' + $Method['dllImport']['module'] + '"'
        if ($Method['dllImport']['entryPoint']) { $line += ', EntryPoint="' + $Method['dllImport']['entryPoint'] + '"' }
        $line += ')]'
    }
    if ($Method['attributes'].Count -gt 0) { $line += '  {' + ($Method['attributes'] -join ', ') + '}' }
    return $line
}

function Format-TypeText {
    param($TypeRecord)
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add('')
    $lines.Add('### ' + $TypeRecord['fullName'])
    $lines.Add('    kind: ' + $TypeRecord['kind'] + '   visibility: ' + $TypeRecord['visibility'] + '   modifiers: ' + ($TypeRecord['modifiers'] -join ' '))
    if ($TypeRecord['baseType']) { $lines.Add('    base: ' + $TypeRecord['baseType']) }
    if ($TypeRecord['interfaces'].Count -gt 0) { $lines.Add('    interfaces: ' + ($TypeRecord['interfaces'] -join ', ')) }
    if ($TypeRecord['attributes'].Count -gt 0) { $lines.Add('    attributes: ' + (($TypeRecord['attributes'] | ForEach-Object { '[' + $_ + ']' }) -join ' ')) }
    if ($TypeRecord['genericParameters'].Count -gt 0) { $lines.Add('    genericParameters: ' + ($TypeRecord['genericParameters'] -join ', ')) }
    if ($TypeRecord['enumUnderlyingType']) { $lines.Add('    enumUnderlyingType: ' + $TypeRecord['enumUnderlyingType']) }
    foreach ($ev in $TypeRecord['enumValues']) { $lines.Add('    enum ' + $ev['name'] + ' = ' + $ev['value']) }
    if ($TypeRecord['fields'].Count -gt 0) {
        $lines.Add('    fields:')
        foreach ($f in $TypeRecord['fields']) {
            $mods = @()
            if ($f['isStatic']) { $mods += 'static' }
            if ($f['isInitOnly']) { $mods += 'readonly' }
            if ($f['isLiteral']) { $mods += 'const' }
            $line = '      ' + $f['visibility'] + ' ' + ($mods -join ' ') + ' ' + $f['type'] + ' ' + $f['name']
            if ($f['constantValue'] -ne $null) { $line += ' = ' + $f['constantValue'] }
            if ($f['attributes'].Count -gt 0) { $line += '  {' + ($f['attributes'] -join ', ') + '}' }
            $lines.Add($line)
        }
    }
    if ($TypeRecord['properties'].Count -gt 0) {
        $lines.Add('    properties:')
        foreach ($p in $TypeRecord['properties']) {
            $accessors = @()
            if ($p['hasGetter']) { $accessors += ('get:' + $p['getterVisibility']) }
            if ($p['hasSetter']) { $accessors += ('set:' + $p['setterVisibility']) }
            $idx = ''
            if ($p['indexParameters'].Count -gt 0) {
                $idxTexts = @()
                foreach ($ip in $p['indexParameters']) { $idxTexts += (Format-ParameterText $ip) }
                $idx = '[' + ($idxTexts -join ', ') + ']'
            }
            $line = '      ' + ($(if ($p['isStatic']) { 'static ' } else { '' })) + $p['type'] + ' ' + $p['name'] + $idx + ' { ' + ($accessors -join '; ') + ' }'
            if ($p['attributes'].Count -gt 0) { $line += '  {' + ($p['attributes'] -join ', ') + '}' }
            $lines.Add($line)
        }
    }
    if ($TypeRecord['constructors'].Count -gt 0) {
        $lines.Add('    constructors:')
        foreach ($c in $TypeRecord['constructors']) { $lines.Add((Format-MethodText $c '      ')) }
    }
    if ($TypeRecord['methods'].Count -gt 0) {
        $lines.Add('    methods:')
        foreach ($m in $TypeRecord['methods']) { $lines.Add((Format-MethodText $m '      ')) }
    }
    if ($TypeRecord['events'].Count -gt 0) {
        $lines.Add('    events:')
        foreach ($e in $TypeRecord['events']) {
            $lines.Add('      ' + $e['handlerType'] + ' ' + $e['name'] + ' { add:' + $e['addVisibility'] + '; remove:' + $e['removeVisibility'] + ' }')
        }
    }
    if ($TypeRecord['nestedTypes'].Count -gt 0) {
        $lines.Add('    nested: ' + ($TypeRecord['nestedTypes'] -join ', '))
    }
    return ($lines -join [Environment]::NewLine)
}

# ----------------------------------------------------------------------------
# загрузка сборки
# ----------------------------------------------------------------------------
Write-Log "== KeyAssort reflection dump =="
Write-Log "Assembly: $AssemblyPath"

# резолвер зависимостей из папки приложения (сборка ClickOnce, deps рядом)
$global:KA_AppDir = $appDir
$resolver = [System.ResolveEventHandler]{
    param($sender, $eventArgs)
    try {
        $simpleName = (New-Object System.Reflection.AssemblyName($eventArgs.Name)).Name
        foreach ($ext in @('.dll', '.exe')) {
            $candidate = Join-Path $global:KA_AppDir ($simpleName + $ext)
            if (Test-Path -LiteralPath $candidate) {
                return [System.Reflection.Assembly]::LoadFrom($candidate)
            }
        }
    } catch { }
    return $null
}
[System.AppDomain]::CurrentDomain.add_AssemblyResolve($resolver)

# Предзагрузка зависимостей из папки приложения: упрощает резолв типов, которые
# ссылаются на System.Data.SQLite / SqlServerCe / OpenXml и т.п.
if (-not $Quiet) { Write-Host 'Preloading dependencies...' }
$preloaded = 0
foreach ($dep in (Get-ChildItem -LiteralPath $appDir -Filter '*.dll' -File)) {
    try {
        [void][System.Reflection.Assembly]::LoadFrom($dep.FullName)
        $preloaded++
    } catch { }
}
Write-Log "Preloaded $preloaded dependencies from $appDir"

$asm = [System.Reflection.Assembly]::LoadFrom($AssemblyPath)
Write-Log "Loaded: $($asm.FullName)"

$sha256 = $null
try {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $fs = [System.IO.File]::OpenRead($AssemblyPath)
    $hashBytes = $sha.ComputeHash($fs)
    $fs.Dispose()
    $sha.Dispose()
    $sha256 = (($hashBytes | ForEach-Object { $_.ToString('x2') }) -join '')
} catch { }

$asmName = $null
$asmVersion = $null
$asmCulture = $null
$asmToken = $null
try {
    $nameObj = $asm.GetName()
    $asmName = $nameObj.Name
    $asmVersion = $nameObj.Version.ToString()
    $asmCulture = $nameObj.CultureName
    $pkt = $nameObj.GetPublicKeyToken()
    if ($pkt -and $pkt.Length -gt 0) { $asmToken = (($pkt | ForEach-Object { $_.ToString('x2') }) -join '') }
} catch { }

$moduleName = $null
$moduleMvid = $null
try {
    $moduleName = $asm.ManifestModule.Name
    $moduleMvid = $asm.ManifestModule.ModuleVersionId.ToString()
} catch { }

$entryPoint = $null
try { if ($asm.EntryPoint) { $entryPoint = $asm.EntryPoint.DeclaringType.FullName + '::' + $asm.EntryPoint.Name } } catch { }

$runtimeVersion = $null
try { $runtimeVersion = $asm.ImageRuntimeVersion } catch { }

# ----------------------------------------------------------------------------
# типы
# ----------------------------------------------------------------------------
$loaderErrors = New-Object System.Collections.Generic.List[string]
$allTypes = @()
try {
    $allTypes = $asm.GetTypes()
} catch [System.Reflection.ReflectionTypeLoadException] {
    $ex = $_.Exception
    foreach ($le in $ex.LoaderExceptions) {
        if ($null -ne $le) { $loaderErrors.Add((Limit-Text $le.Message 400)) }
    }
    $partial = @()
    foreach ($t in $ex.Types) { if ($null -ne $t) { $partial += $t } }
    $allTypes = $partial
} catch {
    $loaderErrors.Add('GetTypes failed: ' + (Limit-Text $_.Exception.Message 400))
    $allTypes = @()
}
Write-Log "Types loaded: $($allTypes.Count)  (loader errors: $($loaderErrors.Count))"

$exportedCount = 0
try { $exportedCount = $asm.GetExportedTypes().Count } catch { }

# ----------------------------------------------------------------------------
# JSON: пролог
# ----------------------------------------------------------------------------
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$jsonWriter = New-Object System.IO.StreamWriter($jsonPath, $false, $utf8NoBom)
$jsonWriter.NewLine = "`n"

$jsonWriter.WriteLine('{')
$jsonWriter.WriteLine('  "schema": "keyassort-dotnet-types/1",')
$jsonWriter.WriteLine('  "generatedUtc": ' + (ConvertTo-JsonString ([DateTime]::UtcNow.ToString('o'))) + ',')
$jsonWriter.WriteLine('  "tool": ' + (ConvertTo-JsonString 'tools/dump_dotnet_api.ps1') + ',')
$jsonWriter.WriteLine('  "note": ' + (ConvertTo-JsonString 'Reflection metadata only: signatures, types, attributes. Method bodies (IL) are not decoded.') + ',')

$asmInfo = [ordered]@{}
$asmInfo['path'] = $AssemblyPath
$asmInfo['fullName'] = $asm.FullName
$asmInfo['name'] = $asmName
$asmInfo['version'] = $asmVersion
$asmInfo['culture'] = $asmCulture
$asmInfo['publicKeyToken'] = $asmToken
$asmInfo['moduleName'] = $moduleName
$asmInfo['moduleMvid'] = $moduleMvid
$asmInfo['entryPoint'] = $entryPoint
$asmInfo['imageRuntimeVersion'] = $runtimeVersion
$asmInfo['sha256'] = $sha256
$asmInfo['fileSize'] = (Get-Item -LiteralPath $AssemblyPath).Length
$asmInfo['typeCount'] = $allTypes.Count
$asmInfo['exportedTypeCount'] = $exportedCount
$jsonWriter.WriteLine('  "assembly": ' + (ConvertTo-JsonValue $asmInfo) + ',')

$refs = @()
try {
    foreach ($r in $asm.GetReferencedAssemblies()) {
        $entry = [ordered]@{}
        $entry['name'] = $r.Name
        $entry['version'] = $r.Version.ToString()
        $entry['culture'] = $r.CultureName
        $pkt = $r.GetPublicKeyToken()
        if ($pkt -and $pkt.Length -gt 0) { $entry['publicKeyToken'] = (($pkt | ForEach-Object { $_.ToString('x2') }) -join '') }
        $refs += $entry
    }
} catch { }
$jsonWriter.WriteLine('  "references": ' + (ConvertTo-JsonValue $refs) + ',')

$resources = @()
try {
    foreach ($rn in $asm.GetManifestResourceNames()) {
        $entry = [ordered]@{}
        $entry['name'] = $rn
        $size = $null
        try {
            $s = $asm.GetManifestResourceStream($rn)
            if ($null -ne $s) { $size = $s.Length; $s.Dispose() }
        } catch { }
        $entry['size'] = $size
        $resources += $entry
    }
} catch { }
$jsonWriter.WriteLine('  "manifestResources": ' + (ConvertTo-JsonValue $resources) + ',')

$asmAttrs = @(Get-AttributeList -Provider $asm -WithArguments -KeepNoise)
$jsonWriter.WriteLine('  "assemblyAttributes": ' + (ConvertTo-JsonValue $asmAttrs) + ',')

$modules = @()
try {
    foreach ($m in $asm.GetModules($false)) {
        $entry = [ordered]@{}
        $entry['name'] = $m.Name
        $entry['fullyQualifiedName'] = $m.FullyQualifiedName
        $entry['mvid'] = $m.ModuleVersionId.ToString()
        $modules += $entry
    }
} catch { }
$jsonWriter.WriteLine('  "modules": ' + (ConvertTo-JsonValue $modules) + ',')

$forwarders = @()
try {
    foreach ($ft in $asm.GetForwardedTypes()) { $forwarders += $ft.FullName }
} catch { }
$jsonWriter.WriteLine('  "typeForwarders": ' + (ConvertTo-JsonValue $forwarders) + ',')
$jsonWriter.WriteLine('  "types": [')

# ----------------------------------------------------------------------------
# текстовый дамп: шапка + индекс
# ----------------------------------------------------------------------------
$textWriter = New-Object System.IO.StreamWriter($textPath, $false, $utf8NoBom)
$textWriter.NewLine = "`n"

$textWriter.WriteLine('=' * 100)
$textWriter.WriteLine('KEYASSORT .NET API DUMP - reflection only (no IL bodies)')
$textWriter.WriteLine('=' * 100)
$textWriter.WriteLine('Generated (UTC): ' + [DateTime]::UtcNow.ToString('o'))
$textWriter.WriteLine('Assembly path  : ' + $AssemblyPath)
$textWriter.WriteLine('Assembly full  : ' + $asm.FullName)
$textWriter.WriteLine('File size      : ' + (Get-Item -LiteralPath $AssemblyPath).Length + ' bytes')
$textWriter.WriteLine('SHA256         : ' + $sha256)
$textWriter.WriteLine('Module         : ' + $moduleName + '  MVID=' + $moduleMvid)
$textWriter.WriteLine('Runtime        : ' + $runtimeVersion)
$textWriter.WriteLine('Entry point    : ' + $entryPoint)
$textWriter.WriteLine('Types          : ' + $allTypes.Count + '   exported: ' + $exportedCount)
$textWriter.WriteLine('')
$textWriter.WriteLine('NOTE: reflection exposes signatures/metadata only. Method bodies are')
$textWriter.WriteLine('      not decoded; "il" is the byte size of the method body.')
$textWriter.WriteLine('')

$textWriter.WriteLine('-' * 100)
$textWriter.WriteLine('ASSEMBLY REFERENCES')
$textWriter.WriteLine('-' * 100)
foreach ($r in $refs) {
    $textWriter.WriteLine(('  {0}, Version={1}, Culture={2}, PublicKeyToken={3}' -f $r['name'], $r['version'], $r['culture'], $r['publicKeyToken']))
}
$textWriter.WriteLine('')

$textWriter.WriteLine('-' * 100)
$textWriter.WriteLine('MANIFEST RESOURCES')
$textWriter.WriteLine('-' * 100)
foreach ($r in $resources) {
    $textWriter.WriteLine('  ' + $r['name'] + '   size=' + $r['size'])
}
$textWriter.WriteLine('')

$textWriter.WriteLine('-' * 100)
$textWriter.WriteLine('ASSEMBLY ATTRIBUTES')
$textWriter.WriteLine('-' * 100)
foreach ($a in $asmAttrs) { $textWriter.WriteLine('  [' + $a + ']') }
$textWriter.WriteLine('')

if ($loaderErrors.Count -gt 0) {
    $textWriter.WriteLine('-' * 100)
    $textWriter.WriteLine('LOADER ERRORS (' + $loaderErrors.Count + ')')
    $textWriter.WriteLine('-' * 100)
    foreach ($e in $loaderErrors) { $textWriter.WriteLine('  ' + $e) }
    $textWriter.WriteLine('')
}

$textWriter.WriteLine('-' * 100)
$textWriter.WriteLine('TYPE INDEX BY NAMESPACE')
$textWriter.WriteLine('-' * 100)
$byNamespace = $allTypes | Group-Object { $_.Namespace } | Sort-Object { $_.Name }
foreach ($group in $byNamespace) {
    $nsLabel = $group.Name
    if ([string]::IsNullOrEmpty($nsLabel)) { $nsLabel = '<global>' }
    $textWriter.WriteLine('')
    $textWriter.WriteLine('[' + $nsLabel + ']  ' + $group.Count + ' types')
    foreach ($t in ($group.Group | Sort-Object { $_.FullName })) {
        $kind = Get-TypeKind $t
        $textWriter.WriteLine('    ' + $t.FullName + '   (' + $kind + ')')
    }
}
$textWriter.WriteLine('')
$textWriter.WriteLine('-' * 100)
$textWriter.WriteLine('TYPES - FULL DETAIL')
$textWriter.WriteLine('-' * 100)

# ----------------------------------------------------------------------------
# основной обход
# ----------------------------------------------------------------------------
$typeErrors = New-Object System.Collections.Generic.List[string]
$processed = 0
$jsonFirst = $true

foreach ($t in ($allTypes | Sort-Object { $_.FullName })) {
    $processed++
    if (-not $Quiet -and ($processed % 200) -eq 0) {
        Write-Host ("  processed {0}/{1} types" -f $processed, $allTypes.Count)
    }

    $record = $null
    $errorText = $null
    try {
        if ($null -eq $t) { throw 'null type handle' }
        $record = New-TypeRecord $t
    } catch {
        $errorText = $t.FullName + ': ' + $_.Exception.GetType().Name + ': ' + (Limit-Text $_.Exception.Message 300)
        $typeErrors.Add($errorText)
        $record = [ordered]@{}
        $record['fullName'] = if ($t) { $t.FullName } else { '<null>' }
        $record['name'] = if ($t) { $t.Name } else { '<null>' }
        $record['namespace'] = if ($t) { $t.Namespace } else { $null }
        $record['error'] = $errorText
    }

    try {
        if (-not $jsonFirst) { $jsonWriter.WriteLine(',') }
        $jsonFirst = $false
        $jsonWriter.Write('    ' + (ConvertTo-JsonValue $record))
    } catch {
        $typeErrors.Add(($record['fullName'] + ': json render failed: ' + (Limit-Text $_.Exception.Message 200)))
    }

    try {
        $textWriter.WriteLine((Format-TypeText $record))
    } catch {
        $textWriter.WriteLine('### ' + $record['fullName'] + '  <text render failed: ' + (Limit-Text $_.Exception.Message 200) + '>')
    }
}

$jsonWriter.WriteLine('')
$jsonWriter.WriteLine('  ],')

$errorsAll = @()
foreach ($e in $loaderErrors) { $errorsAll += ('loader: ' + $e) }
foreach ($e in $typeErrors) { $errorsAll += ('type: ' + $e) }
$jsonWriter.WriteLine('  "errors": ' + (ConvertTo-JsonValue $errorsAll) + ',')
$jsonWriter.WriteLine('  "summary": ' + (ConvertTo-JsonValue ([ordered]@{ 'typesWritten' = $processed; 'typeErrors' = $typeErrors.Count; 'loaderErrors' = $loaderErrors.Count })))
$jsonWriter.WriteLine('}')
$jsonWriter.Flush()
$jsonWriter.Dispose()

$textWriter.WriteLine('')
$textWriter.WriteLine('-' * 100)
$textWriter.WriteLine('ERRORS (' + $typeErrors.Count + ')')
$textWriter.WriteLine('-' * 100)
foreach ($e in $typeErrors) { $textWriter.WriteLine('  ' + $e) }
$textWriter.WriteLine('')
$textWriter.WriteLine('END OF DUMP')
$textWriter.Flush()
$textWriter.Dispose()

[System.AppDomain]::CurrentDomain.remove_AssemblyResolve($resolver)

Write-Log ''
Write-Log "JSON: $jsonPath"
Write-Log "TEXT: $textPath"
Write-Log ("Types: {0}  type errors: {1}  loader errors: {2}" -f $processed, $typeErrors.Count, $loaderErrors.Count)
