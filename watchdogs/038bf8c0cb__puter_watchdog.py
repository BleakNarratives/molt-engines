import sys
import re
import time
import os

# Common Python and shell error patterns to catch on the fly
TRACEBACK_PATTERNS = [
    re.compile(r"Traceback \(most recent call last\):"),
    re.compile(r"(FileNotFoundError|ModuleNotFoundError|TypeError|ValueError|KeyError|AttributeError):.*"),
    re.compile(r"subprocess\.CalledProcessError:.*")
]

def analyze_exception_block(error_lines):
    full_block = "\n".join(error_lines)
    print("\n" + "="*50)
    print("🚨 [PuterWatchdog] Exception Intercepted in Terminal Stream")
    print("="*50)
    
    # Analyze common failure modes and provide immediate solutions
    if "ModuleNotFoundError" in full_block:
        match = re.search(r"No module named '([^']+)'", full_block)
        mod_name = match.group(1) if match else "unknown"
        print(f"💡 **Diagnosis:** Missing dependency package.")
        print(f"🛠️ **Immediate Fix:** Run `pip install {mod_name}` or check your PYTHONPATH.")
        
    elif "FileNotFoundError" in full_block:
        match = re.search(r"No such file or directory: '([^']+)'", full_block)
        path_name = match.group(1) if match else "unknown path"
        print(f"💡 **Diagnosis:** Path drift or missing asset file.")
        print(f"🛠️ **Immediate Fix:** Verify absolute paths via RootBase structure or check directory existence: `mkdir -p {os.path.dirname(path_name)}`")
        
    elif "TypeError" in full_block:
        print(f"💡 **Diagnosis:** Operand or type mismatch (e.g., math operation on a string or malformed dictionary syntax).")
        print(f"🛠️ **Immediate Fix:** Inspect the exact line referenced in the traceback for rogue operators or unquoted keys.")
        
    else:
        print(f"💡 **Diagnosis:** Unhandled execution exception.")
        print(f"🛠️ **Immediate Fix:** Review local variable state or wrap the execution block in a try-except debugger.")
    
    print("="*50 + "\n")

def watch_stream():
    print("[PuterWatchdog] Active and listening to terminal pipe for tracebacks...")
    buffer = []
    capturing = False
    
    try:
        for line in sys.stdin:
            # Print the terminal line through normally so you don't lose normal output
            sys.stdout.write(line)
            sys.stdout.flush()
            
            # Check for start of traceback
                if "Traceback (most recent call last):" in line:
                capturing = True
                buffer = [line.strip()]
                continue
                
            if capturing:
                buffer.append(line.strip())
                # Detect end of traceback (when a line doesn't start with whitespace or error name)
                if line.strip() and not line.startswith(" ") and not line.startswith("\t") and "Error" not in line and "Exception" not in line:
                    capturing = False
                    analyze_exception_block(buffer)
                    buffer = []
    except KeyboardInterrupt:
        print("\n[PuterWatchdog] Watchdog deactivated.")

if __name__ == "__main__":
    watch_stream()
