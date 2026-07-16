/**
 * List all exports from GameAssembly.dll to find hookable functions.
 */

"use strict";

var ga = Process.findModuleByName("GameAssembly.dll");
if (!ga) {
    console.log("ERROR: GameAssembly.dll not found");
} else {
    console.log("GameAssembly.dll at " + ga.base);
    console.log("Size: " + ga.size);

    var exports = ga.enumerateExports();
    console.log("\nTotal exports: " + exports.length);

    // Show all exports that might be useful for chat
    console.log("\n=== String-related exports ===");
    exports.filter(function(e) {
        return e.name.toLowerCase().indexOf("string") >= 0;
    }).forEach(function(e) {
        console.log("  " + e.name + " @ " + e.address);
    });

    console.log("\n=== Chat/Message-related exports ===");
    exports.filter(function(e) {
        var n = e.name.toLowerCase();
        return n.indexOf("chat") >= 0 || n.indexOf("message") >= 0 || n.indexOf("text") >= 0;
    }).forEach(function(e) {
        console.log("  " + e.name + " @ " + e.address);
    });

    console.log("\n=== UI-related exports ===");
    exports.filter(function(e) {
        var n = e.name.toLowerCase();
        return n.indexOf("ui") >= 0 || n.indexOf("label") >= 0 || n.indexOf("textmesh") >= 0;
    }).forEach(function(e) {
        console.log("  " + e.name + " @ " + e.address);
    });

    console.log("\n=== All il2cpp_ exports ===");
    var il2cpp = exports.filter(function(e) {
        return e.name.indexOf("il2cpp_") === 0;
    });
    il2cpp.forEach(function(e) {
        console.log("  " + e.name);
    });
    console.log("Total il2cpp_ exports: " + il2cpp.length);

    console.log("\n=== All exports (first 50) ===");
    exports.slice(0, 50).forEach(function(e) {
        console.log("  " + e.name + " @ " + e.address);
    });
}
