#include <fontconfig/fontconfig.h>
#include <ft2build.h>
#include FT_FREETYPE_H
#include <algorithm>
#include <array>
#include <cmath>
#include <glib.h>
#include <iostream>
#include <numeric>
#include <vector>

namespace {
constexpr int N = 32, Cells = 8, Channels = 5;
using Image = std::array<float, N * N>;
using Features = std::array<float, Cells * Cells * Channels>;
struct Shape {
  Features features{};
  float logPerimeter = 0;
  std::array<unsigned char, N * N> distance{};
  std::vector<unsigned short> ink;
};

// Crop the ink, leaving a margin for gradient sampling. Allow moderate
// aspect correction, but preserve the distinction between lines and boxes.
bool describe(const unsigned char *data, int w, int h, int pitch, Shape &s) {
  int left = w, right = -1, top = h, bottom = -1;
  for (int y = 0; y < h; y++)
    for (int x = 0; x < w; x++)
      if (data[y * pitch + x] > 48) {
        left = std::min(left, x);
        right = std::max(right, x);
        top = std::min(top, y);
        bottom = std::max(bottom, y);
      }
  if (right < left)
    return false;
  int width = right - left + 1, height = bottom - top + 1;
  float longest = std::max(width, height);
  float sx = (N - 4) / std::max(width * 1.f, longest * .78f);
  float sy = (N - 4) / std::max(height * 1.f, longest * .78f);
  Image a{};
  // Splat source pixels onto the smaller grid with bilinear weights.
  for (int y = top; y <= bottom; y++)
    for (int x = left; x <= right; x++) {
      float u = (x - (left + right) * .5f) * sx + (N - 1) * .5f;
      float v = (y - (top + bottom) * .5f) * sy + (N - 1) * .5f;
      int i = int(v) * N + int(u);
      float dx = u - int(u), dy = v - int(v), p = data[y * pitch + x] / 255.f;
      a[i] += p * (1 - dx) * (1 - dy);
      a[i + 1] += p * dx * (1 - dy);
      a[i + N] += p * (1 - dx) * dy;
      a[i + N + 1] += p * dx * dy;
    }
  float peak = *std::max_element(a.begin(), a.end());
  s.distance.fill(12);
  for (int i = 0; i < N * N; i++) {
    a[i] /= peak;
    if (a[i] > .32f) {
      s.ink.push_back(i);
      s.distance[i] = 0;
    }
  }
  // Measure exposed pixel edges before the distance transform. The log
  // makes a perimeter ratio count equally for simple and complex glyphs.
  int perimeter = 0;
  for (int i : s.ink) {
    perimeter += 4;
    if (i % N && !s.distance[i - 1])
      perimeter -= 2;
    if (i >= N && !s.distance[i - N])
      perimeter -= 2;
  }
  s.logPerimeter = std::log(float(perimeter));

  // Pool in ink quantiles separately for the top/bottom and left/right.
  // Blend across the central five pixels to keep crossing strokes continuous.
  std::array<float, N> topCols{}, bottomCols{}, leftRows{}, rightRows{},
      blend{};
  for (int i = 0; i < N; ++i)
    blend[i] = std::clamp(.5f + (i - (N - 1) * .5f) / 5.f, 0.f, 1.f);
  for (int y = 0; y < N; ++y) {
    for (int x = 0; x < N; ++x) {
      float ink = a[y * N + x];
      topCols[x] += ink * (1 - blend[y]);
      bottomCols[x] += ink * blend[y];
      leftRows[y] += ink * (1 - blend[x]);
      rightRows[y] += ink * blend[x];
    }
  }
  auto normalize = [](auto &axis, float weight) {
    const float mass = std::accumulate(axis.begin(), axis.end(), 0.f);
    float before = 0;
    for (int i = 0; i < N; i++) {
      float ink = axis[i];
      float position = (i + .5f) / N;
      float quantile = mass > 0 ? (before + .5f * ink) / mass : position;
      axis[i] = std::lerp(position, quantile, weight) * Cells - .5f;
      before += ink;
    }
  };
  normalize(topCols, .7f);
  normalize(bottomCols, .7f);
  normalize(leftRows, .8f);
  normalize(rightRows, .8f);

  // Four unsigned gradient bins plus ink density, pooled into overlapping
  // cells.
  for (int y = 1; y < N - 1; y++)
    for (int x = 1; x < N - 1; x++) {
      int i = y * N + x;
      float gx = a[i + 1] - a[i - 1], gy = a[i + N] - a[i - N];
      float diagonal = std::min(std::abs(gx), std::abs(gy));
      float bins[Channels] = {std::abs(gx) - diagonal, 0,
                              std::abs(gy) - diagonal, 0, a[i] * .15f};
      bins[gx * gy > 0 ? 1 : 3] = diagonal * 1.4142f;
      float u = std::lerp(topCols[x], bottomCols[x], blend[y]);
      float v = std::lerp(leftRows[y], rightRows[y], blend[x]);
      int cx = std::floor(u), cy = std::floor(v);
      for (int r = std::max(0, cy); r <= std::min(Cells - 1, cy + 1); r++)
        for (int c = std::max(0, cx); c <= std::min(Cells - 1, cx + 1); c++) {
          float weight = (1 - std::abs(u - c)) * (1 - std::abs(v - r));
          for (int k = 0; k < Channels; k++)
            s.features[(r * Cells + c) * Channels + k] += weight * bins[k];
        }
    }
  auto &f = s.features;
  float norm =
      std::sqrt(std::inner_product(f.begin(), f.end(), f.begin(), 0.f));
  for (float &val : f)
    val /= norm;
  // Two-pass chamfer distance transform, in half-pixel units.
  auto &d = s.distance;
  for (int step : {1, -1})
    for (int j = 0; j < N * N; j++) {
      int i = step > 0 ? j : N * N - 1 - j;
      bool row = i / N != (step > 0 ? 0 : N - 1);
      if (row)
        d[i] = std::min<int>(d[i], d[i - step * N] + 2);
      if (i % N != (step > 0 ? 0 : N - 1))
        d[i] = std::min<int>(d[i], d[i - step] + 2);
      if (row && i % N > 0)
        d[i] = std::min<int>(d[i], d[i - step * N - 1] + 3);
      if (row && i % N < N - 1)
        d[i] = std::min<int>(d[i], d[i - step * N + 1] + 3);
    }
  return true;
}
struct Glyph {
  unsigned code;
  bool han;
  bool common;
  Shape shape;
};
std::vector<Glyph> glyphs;
// Use legacy character repertoires as a frequency proxy, independent of
// which fonts happen to be installed. These three encodings are stateless.
std::array<bool, 65536> commonHan() {
  std::array<bool, 65536> common{};
  auto include = [&](const char *encoding, unsigned first, unsigned last) {
    GIConv decoder = g_iconv_open("UTF-8", encoding);
    if (decoder == GIConv(-1))
      throw std::runtime_error(encoding);
    for (unsigned code = first; code <= last; ++code) {
      char bytes[] = {char(code >> 8), char(code & 255)}, utf8[8];
      char *in = bytes, *out = utf8;
      size_t remaining = sizeof bytes, space = sizeof utf8;
      if (g_iconv(decoder, &in, &remaining, &out, &space) == size_t(-1))
        continue;
      auto cp = g_utf8_get_char(utf8);
      if (cp < common.size())
        common[cp] = true;
    }
    g_iconv_close(decoder);
  };
  include("GB2312", 0xb0a1, 0xf7fe);
  include("BIG5", 0xa440, 0xc67e);
  include("EUC-JP", 0xb0a1, 0xcfd3);
  return common;
}

void build() {
  const auto common = commonHan();
  FT_Library lib;
  if (FT_Init_FreeType(&lib))
    throw std::runtime_error("FreeType initialization failed");
  FcPattern *pat = FcNameParse((const FcChar8 *)"sans:lang=zh-cn");
  FcConfigSubstitute(nullptr, pat, FcMatchPattern);
  FcDefaultSubstitute(pat);
  FcResult result;
  FcFontSet *fonts = FcFontSort(nullptr, pat, FcTrue, nullptr, &result);
  if (!fonts)
    throw std::runtime_error("No fonts");
  std::vector<bool> seen(0x110000);
  for (int n = 0; n < fonts->nfont; n++) {
    FcChar8 *file;
    int index = 0;
    auto font = fonts->fonts[n];
    if (FcPatternGetString(font, FC_FILE, 0, &file) != FcResultMatch)
      continue;
    FcPatternGetInteger(font, FC_INDEX, 0, &index);
    FT_Face face;
    if (FT_New_Face(lib, (const char *)file, index, &face))
      continue;
    if (!FT_Select_Charmap(face, FT_ENCODING_UNICODE) &&
        !FT_Set_Pixel_Sizes(face, 0, 64)) {
      FT_UInt gid;
      for (auto cp = FT_Get_First_Char(face, &gid); gid && cp < seen.size();
           cp = FT_Get_Next_Char(face, cp, &gid)) {
        if (seen[cp] || !g_unichar_isgraph(cp) ||
            g_unichar_type(cp) == G_UNICODE_PRIVATE_USE)
          continue;
        if (FT_Load_Glyph(face, gid,
                          FT_LOAD_RENDER | FT_LOAD_NO_HINTING |
                              FT_LOAD_NO_BITMAP))
          continue;
        auto &b = face->glyph->bitmap;
        if (b.pixel_mode != FT_PIXEL_MODE_GRAY)
          continue;
        Shape s;
        if (describe(b.buffer, b.width, b.rows, b.pitch, s)) {
          seen[cp] = true;
          bool han = g_unichar_get_script(cp) == G_UNICODE_SCRIPT_HAN;
          bool regular = cp < common.size() && (!han || common[cp]);
          glyphs.push_back({unsigned(cp), han, regular, std::move(s)});
        }
      }
    }
    FT_Done_Face(face);
  }
  FcFontSetDestroy(fonts);
  FcPatternDestroy(pat);
  FT_Done_FreeType(lib);
}
float mismatch(const Shape &a, const Shape &b) {
  int sum = 0;
  for (auto p : a.ink)
    sum += b.distance[p];
  return float(sum) / a.ink.size();
}
void query(char mode, const unsigned char *pixels) {
  // Lowercase requests limit the pool before selecting the top 500.
  const bool includeRare = g_ascii_isupper(mode);
  mode = g_ascii_toupper(mode);
  Shape q;
  if (!describe(pixels, 64, 64, 64, q))
    return;
  std::vector<std::pair<float, size_t>> scores;
  for (size_t i = 0; i < glyphs.size(); i++) {
    auto &g = glyphs[i];
    if (!includeRare && !g.common)
      continue;
    if ((mode == 'H' && !g.han) || (mode == 'S' && g.han))
      continue;
    auto &f = g.shape.features;
    scores.emplace_back(
        1 - std::inner_product(f.begin(), f.end(), q.features.begin(), 0.f), i);
  }
  size_t count = std::min<size_t>(scores.size(), 500);
  std::partial_sort(scores.begin(), scores.begin() + count, scores.end());
  scores.resize(count);
  // Absolute alignment can be poor when a component is displaced (広).
  // Keep two independent rankings so a large Chamfer distance alone
  // cannot bury a good match on gradients and outline complexity.
  auto spatial = scores;
  for (auto &[cost, i] : spatial) {
    const auto &s = glyphs[i].shape;
    cost += .09f * (mismatch(s, q) + mismatch(q, s));
  }
  for (auto &[cost, i] : scores)
    cost += .10f * std::abs(q.logPerimeter - glyphs[i].shape.logPerimeter);

  // Weighted reciprocal rank fusion. Identical outlines share a rank.
  std::vector<float> combined(glyphs.size());
  auto vote = [&](auto &ranking, float weight) {
    std::sort(ranking.begin(), ranking.end());
    size_t rank = 1;
    for (size_t j = 0; j < ranking.size(); j++) {
      if (j && ranking[j].first != ranking[j - 1].first)
        rank = j + 1;
      combined[ranking[j].second] -= weight / rank;
    }
  };
  vote(scores, 1.f);
  vote(spatial, .5f);
  for (auto &[cost, i] : scores)
    cost = combined[i];

  // Put unified ideographs before visually identical Kangxi radicals.
  auto radical = [](size_t i) {
    auto cp = glyphs[i].code;
    return cp >= 0x2e80 && cp <= 0x2fdf;
  };
  std::sort(scores.begin(), scores.end(), [&](auto a, auto b) {
    if (a.first == b.first && radical(a.second) != radical(b.second))
      return !radical(a.second);
    return a < b;
  });
  for (size_t j = 0; j < std::min<size_t>(50, count); j++)
    std::cout << glyphs[scores[j].second].code << ' ';
}
} // namespace
int main() {
  build();
  size_t han = 0, common = 0, commonHanCount = 0;
  for (const auto &g : glyphs) {
    han += g.han;
    common += g.common;
    commonHanCount += g.common && g.han;
  }
  std::cout << glyphs.size() << ' ' << han << ' ' << common << ' '
            << commonHanCount << std::endl;
  char mode;
  unsigned char pixels[64 * 64];
  while (std::cin.get(mode) &&
         std::cin.read(reinterpret_cast<char *>(pixels), sizeof pixels)) {
    query(mode, pixels);
    std::cout << std::endl;
  }
}
