# Java Installation for Ghidra

Ghidra requires **Java 17 or newer**. Here's how to install it:

## Which Java Version?

- **Minimum:** Java 17
- **Recommended:** Java 21 (latest LTS - Long-Term Support)
- **Latest:** Java 25 (works fine, but not LTS)

**LTS versions** (17, 21) get longer support and are more stable. **Non-LTS versions** (22-25) are newer but have shorter support cycles.

**For Ghidra: Either Java 21 or 25 works great!**

## Option 1: Microsoft OpenJDK (Recommended for Windows)

1. Download from: https://learn.microsoft.com/en-us/java/openjdk/download
2. Choose: **Microsoft Build of OpenJDK 21** (LTS) or **25** (latest)
3. Select: **Windows x64 MSI installer**
4. Run the installer
5. Use default settings (includes adding to PATH)

## Option 2: Oracle JDK

1. Download from: https://www.oracle.com/java/technologies/downloads/
2. Choose: **Java 21 LTS** or **Java 25** (latest)
3. Select: **Windows x64 Installer**
4. Run the installer

## Option 3: Adoptium (Eclipse Temurin)

1. Download from: https://adoptium.net/
2. Choose: **Java 21 (LTS)** or latest available
3. Select: **Windows x64 .msi**
4. Run the installer

## Verify Installation

After installing, open a NEW Command Prompt and run:

```cmd
java -version
```

You should see something like:
```
openjdk version "21.0.x" 2024-xx-xx
```

## Launch Ghidra

Once Java is installed:

**On Windows:**
```cmd
cd C:\Users\84dan\Projects\mnm-item-db\reverse_engineering
ghidra_11.2.1_PUBLIC\ghidraRun.bat
```

**Or double-click:**
```
reverse_engineering\ghidra_11.2.1_PUBLIC\ghidraRun.bat
```

## Troubleshooting

### "java is not recognized"

1. Restart your computer after installing Java
2. Check Environment Variables:
   - Press Win+R, type: `sysdm.cpl`
   - Advanced → Environment Variables
   - Look for `JAVA_HOME` or Java in `Path`

### "Wrong Java version"

Ghidra needs Java 17+. If you have Java 8 or 11, install a newer version.

### "Ghidra won't start"

Try running from Command Prompt to see error messages:
```cmd
cd reverse_engineering\ghidra_11.2.1_PUBLIC
ghidraRun.bat
```

## Next Steps

Once Ghidra launches:
1. See `GHIDRA_SETUP.md` for creating your first project
2. Follow `REVERSE_ENGINEERING_GUIDE.md` for finding chat functions
