# Local-only hardware inventory (nothing is uploaded). Run in PowerShell, paste the output to your assistant.
Get-CimInstance Win32_Processor | Select Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed
Get-CimInstance Win32_ComputerSystem | Select @{n='RAM_GB';e={[math]::Round($_.TotalPhysicalMemory/1GB,1)}}
(Get-CimInstance Win32_OperatingSystem) | Select Caption,Version,@{n='FreeRAM_GB';e={[math]::Round($_.FreePhysicalMemory/1MB,1)}}
Get-CimInstance Win32_VideoController | Select Name,AdapterRAM
Get-PSDrive C | Select @{n='Free_GB';e={[math]::Round($_.Free/1GB,1)}}
python --version
