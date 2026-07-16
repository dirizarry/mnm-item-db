// Enum value extractor using frida-il2cpp-bridge (globalThis.Il2Cpp provided by the prepended bundle).
// Walks every image/class; for each enum, reads each literal field's value (the real underlying
// integer, including [Flags]/explicit values). Sends results to the Python runner in batches.
//
// Enum literal fields in IL2CPP are FIELD_ATTRIBUTE_LITERAL | STATIC; their value is the field's
// default value. frida-il2cpp-bridge exposes Il2Cpp.Field.value for literal fields, returning the
// boxed constant. We read it as a number/bignum.

rpc.exports = {
  dump: function () {
    return new Promise(function (resolve) {
      Il2Cpp.perform(function () {
        var out = [];
        var images = Il2Cpp.domain.assemblies.map(function (a) { return a.image; });
        for (var ai = 0; ai < images.length; ai++) {
          var img = images[ai];
          var classes;
          try { classes = img.classes; } catch (e) { continue; }
          for (var ci = 0; ci < classes.length; ci++) {
            var k = classes[ci];
            var isEnum = false;
            try { isEnum = k.isEnum; } catch (e) { isEnum = false; }
            if (!isEnum) continue;
            var members = [];
            var fields;
            try { fields = k.fields; } catch (e) { continue; }
            for (var fi = 0; fi < fields.length; fi++) {
              var f = fields[fi];
              var name;
              try { name = f.name; } catch (e) { continue; }
              if (name === "value__") continue;
              // literal enum member: static + literal
              var isLiteral = false;
              try { isLiteral = f.isLiteral; } catch (e) {}
              if (!isLiteral) {
                // fall back: skip non-literal (shouldn't happen for enum members)
                continue;
              }
              var val = null;
              try {
                var v = f.value;            // boxed constant
                if (v === null || v === undefined) { val = null; }
                else if (typeof v === "number") { val = v; }
                else if (typeof v === "object" && v.toString) { val = v.toString(); } // Int64/UInt64
                else { val = String(v); }
              } catch (e) {
                try { val = "ERR:" + e.message; } catch (e2) { val = "ERR"; }
              }
              members.push([name, (val === null ? null : String(val))]);
            }
            out.push({
              image: img.name,
              namespace: k.namespace || "",
              name: k.name,
              members: members
            });
          }
        }
        resolve(out);
      });
    });
  }
};
