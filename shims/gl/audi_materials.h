/* Audi EAL's 23 built-in materials ship with Tegra programs but empty
 * GLSL. Match the program identifiers and use the reflected attribute
 * and uniform names. All other KZB materials use their own GLSL. */
#define POS "attribute vec3 kzPosition; uniform mat4 kzProjectionCameraWorldMatrix;"
#define UV "attribute vec2 kzTextureCoordinate0; varying mediump vec2 uv;"
#define BEGIN "void main(){ gl_Position=kzProjectionCameraWorldMatrix*vec4(kzPosition,1.0);"
#define TEX POS UV
#define FRAG "precision mediump float; varying mediump vec2 uv;"
#define LAYER FRAG "uniform sampler2D LayerRenderTexture;"
#define MOD "uniform lowp vec4 ealModulateColor; varying lowp vec4 tint;"
#define BLEND "uniform lowp float BlendIntensity;"
#define COLOR "varying lowp vec4 tint;"
#define ATLAS TEX MOD "uniform vec4 ealAtlasCoords;"
#define SAMP "texture2D(LayerRenderTexture,uv)"
static const char *material(unsigned id) {
  switch(id) {
  case 0x83f34cd3: return TEX "attribute vec4 kzColor0; uniform lowp vec4 ealFontColor;" COLOR BEGIN "uv=kzTextureCoordinate0;tint=kzColor0*ealFontColor;}";
  case 0xfafa9cec: return LAYER COLOR BLEND "void main(){if(" SAMP ".r*tint.a*BlendIntensity<0.01)discard;gl_FragColor=vec4(tint.rgb,1.0)*(tint.a*" SAMP ".r*BlendIntensity);}";
  case 0x2078722e: return TEX BEGIN "uv=kzTextureCoordinate0;}";
  case 0xa222d499: return LAYER BLEND "uniform lowp vec4 ealFontColor;void main(){if(" SAMP ".r*ealFontColor.a*BlendIntensity<0.01)discard;gl_FragColor=vec4(ealFontColor.rgb,1.0)*(ealFontColor.a*" SAMP ".r*BlendIntensity);}";
  case 0x35642b57: case 0xe6849afd:
    return TEX MOD BLEND BEGIN "uv=kzTextureCoordinate0;tint=ealModulateColor;tint.a*=BlendIntensity;}";
  case 0x00de4297: case 0x656129cf: case 0x12ef920b:
    return FRAG COLOR "uniform sampler2D Texture;void main(){vec4 c=texture2D(Texture,uv)*tint;if(c.a<0.01)discard;gl_FragColor=c;}";
  case 0x6d88be42: return "attribute vec4 kzColor0;attribute vec3 kzPosition;uniform mat4 kzWorldMatrix;" COLOR "void main(){tint=kzColor0;gl_Position=kzWorldMatrix*vec4(kzPosition,1.0);}";
  case 0x57dce5f2: return COLOR "void main(){gl_FragColor=tint;}";
  case 0x09f7bae7: return "attribute vec3 kzPosition;uniform mat4 kzWorldMatrix;void main(){gl_Position=kzWorldMatrix*vec4(kzPosition,1.0);}";
  case 0x14387506: return "void main(){gl_FragColor=vec4(1.0);}";
  case 0x2b5d253c: return ATLAS "uniform lowp float LayerRenderOpacity;" BEGIN "uv=ealAtlasCoords.xy+kzTextureCoordinate0*ealAtlasCoords.zw;tint=ealModulateColor;tint.a*=LayerRenderOpacity;}";
  case 0xfc94004e: return ATLAS BEGIN "uv=ealAtlasCoords.xy+kzTextureCoordinate0*ealAtlasCoords.zw;tint=ealModulateColor;}";
  case 0xdf8011f8: case 0x36babe82: case 0x7afd2ac0: case 0x70711556:
    return LAYER COLOR "void main(){gl_FragColor=" SAMP "*tint;}";
  case 0x8b878de3: return POS BEGIN "}";
  case 0x4aa98606: return "void main(){gl_FragColor=vec4(0.,1.,0.,1.);}";
  case 0xe37eac83: case 0x79cc55df: return "uniform lowp vec4 Emissive;void main(){gl_FragColor=Emissive;}";
  case 0xa501f6e1: return "void main(){gl_FragColor=vec4(1.,0.,0.,0.);}";
  case 0xb8ad1119: return FRAG "uniform sampler2D Texture;void main(){gl_FragColor=texture2D(Texture,uv);}";
  case 0x1a53d1ef: return POS "uniform mat4 kzProjectionMatrix,kzCameraMatrix,kzWorldMatrix;uniform lowp vec4 Emissive;" COLOR "void main(){gl_Position=kzProjectionMatrix*kzCameraMatrix*kzWorldMatrix*vec4(kzPosition,1.);tint=Emissive;}";
  case 0x150d105d: return COLOR "void main(){gl_FragColor=tint;}";
  case 0x4735557f: return LAYER "uniform lowp float LayerRenderOpacity;void main(){gl_FragColor=" SAMP ";gl_FragColor.a*=LayerRenderOpacity;}";
  case 0xf4e2d7fa: return LAYER "void main(){gl_FragColor=" SAMP ";}";
  case 0xe9a829c2: return FRAG "uniform sampler2D LayerCompositionTexture;uniform lowp float LayerOpacity;void main(){gl_FragColor=texture2D(LayerCompositionTexture,uv)*LayerOpacity;}";
  case 0xf1644a59: return FRAG "uniform sampler2D LayerCompositionTexture;void main(){gl_FragColor=texture2D(LayerCompositionTexture,uv);}";
  case 0x9e599362: return FRAG "uniform sampler2D TransitionLayerTexture0,TransitionLayerTexture1;uniform lowp float LayerOpacity,TransitionLayerPhase;void main(){gl_FragColor=mix(texture2D(TransitionLayerTexture0,uv),texture2D(TransitionLayerTexture1,uv),TransitionLayerPhase)*LayerOpacity;}";
  default:return NULL;
  }
}
static void audi_binary(U *a) {
  U shader,code;
  if (a[0]!=1 || a[2]!=0x890b || a[4]<4 || !loadguest(a[1],&shader,4) ||
      !loadguest(a[3],&code,4)) return;
  const char *src=material(__builtin_bswap32(code));
  if (!src) { fprintf(calls,"unsupported Audi program %08x\n",code); return; }
  G(ShaderSource,void,U,I,P,P)(shader,1,&src,NULL);
  G(CompileShader,void,U)(shader);
  I ok=0;
  G(GetShaderiv,void,U,U,P)(shader,0x8b81,&ok);
  if (!ok) fprintf(calls,"Audi compile failed %08x\n",code);
}
