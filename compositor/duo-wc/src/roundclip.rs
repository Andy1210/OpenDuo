//! A window's surface cut to a rounded rectangle: the corners of a carried
//! window's picture, whatever lies under them.
//!
//! The surface is drawn from its own buffer with a texture shader that knows
//! where in the picture each pixel falls ([`Map`], pure): the corners fade
//! out over one pixel. No texture of its own, no extra pass.

use smithay::backend::renderer::element::{Element as RenderedElement, Id, Kind, RenderElement};
use smithay::backend::renderer::gles::{
    GlesError, GlesFrame, GlesRenderer, GlesTexProgram, Uniform, UniformName, UniformType,
};
use smithay::backend::renderer::utils::{CommitCounter, DamageSet, OpaqueRegions};
use smithay::utils::user_data::UserDataMap;
use smithay::utils::{Buffer, Physical, Point, Rectangle, Scale, Size, Transform};

use crate::fx::Thumb;

/// `map`, `origin`: from texture coordinates to pixels of the picture;
/// `size`: the picture's; `radius`: its corners'.
const SRC: &str = r#"#version 100
//_DEFINES_
#if defined(EXTERNAL)
#extension GL_OES_EGL_image_external : require
#endif
precision highp float;
#if defined(EXTERNAL)
uniform samplerExternalOES tex;
#else
uniform sampler2D tex;
#endif
uniform float alpha;
varying vec2 v_coords;
#if defined(DEBUG_FLAGS)
uniform float tint;
#endif
uniform vec4 map;
uniform vec2 origin;
uniform vec2 size;
uniform float radius;
void main() {
    vec4 color = texture2D(tex, v_coords);
#if defined(NO_ALPHA)
    color = vec4(color.rgb, 1.0);
#endif
    vec2 p = v_coords.x * map.xy + v_coords.y * map.zw + origin;
    vec2 q = abs(p - size * 0.5) - size * 0.5 + vec2(radius);
    float d = min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - radius;
    gl_FragColor = color * clamp(0.5 - d, 0.0, 1.0) * alpha;
}
"#;

/// Compile the shader (once, crate::fx keeps it).
pub fn compile(renderer: &mut GlesRenderer) -> Result<GlesTexProgram, GlesError> {
    renderer.compile_custom_texture_shader(
        SRC,
        &[
            UniformName::new("map", UniformType::_4f),
            UniformName::new("origin", UniformType::_2f),
            UniformName::new("size", UniformType::_2f),
            UniformName::new("radius", UniformType::_1f),
        ],
    )
}

/// The buffer a surface is drawn from.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Source {
    pub size: Size<i32, Buffer>,
    pub transform: Transform,
    pub y_inverted: bool,
}

/// Where a texture coordinate falls in the picture (physical px from its top
/// left): `x * v.x + y * v.y + origin`.
#[derive(Debug, Clone, Copy, PartialEq)]
struct Map {
    x: (f64, f64),
    y: (f64, f64),
    origin: (f64, f64),
}

impl Map {
    /// For the part `src` of the buffer drawn at `dst`, the picture being at
    /// `picture` (both in the output's frame).
    fn new(
        source: Source,
        src: Rectangle<f64, Buffer>,
        dst: Rectangle<i32, Physical>,
        picture: Rectangle<i32, Physical>,
    ) -> Map {
        let unit = Size::<f64, Buffer>::from((1.0, 1.0));
        let at = |u: f64, v: f64| {
            let v = if source.y_inverted { -v } else { v };
            let share: Point<f64, Buffer> = (
                (u * source.size.w as f64 - src.loc.x) / src.size.w,
                (v * source.size.h as f64 - src.loc.y) / src.size.h,
            )
                .into();
            let p = source.transform.transform_point_in(share, &unit);
            (
                p.x * dst.size.w as f64 + (dst.loc.x - picture.loc.x) as f64,
                p.y * dst.size.h as f64 + (dst.loc.y - picture.loc.y) as f64,
            )
        };
        let (o, x, y) = (at(0.0, 0.0), at(1.0, 0.0), at(0.0, 1.0));
        Map { x: (x.0 - o.0, x.1 - o.1), y: (y.0 - o.0, y.1 - o.1), origin: o }
    }
}

/// The part of `region` no corner touches: what lies between the picture's
/// corner rows (all in one frame).
fn clear_of_corners(
    region: Rectangle<i32, Physical>,
    picture: Rectangle<i32, Physical>,
    radius: f64,
) -> Option<Rectangle<i32, Physical>> {
    let r = radius.ceil() as i32;
    let rows = picture.size.h - 2 * r;
    if rows <= 0 {
        return None;
    }
    let middle = Rectangle::new(
        (picture.loc.x, picture.loc.y + r).into(),
        Size::<i32, Physical>::from((picture.size.w, rows)),
    );
    region.intersection(middle)
}

/// A surface of a window, drawn inside the picture's rounded corners.
pub struct RoundedSurface {
    inner: Thumb,
    source: Source,
    program: GlesTexProgram,
    picture: Rectangle<i32, Physical>,
    /// Physical px.
    radius: f64,
}

impl RoundedSurface {
    pub fn new(
        inner: Thumb,
        source: Source,
        program: GlesTexProgram,
        picture: Rectangle<i32, Physical>,
        radius: f64,
    ) -> Self {
        let radius = radius.min(picture.size.w.min(picture.size.h) as f64 / 2.0).max(0.0);
        RoundedSurface { inner, source, program, picture, radius }
    }
}

impl RenderedElement for RoundedSurface {
    fn id(&self) -> &Id {
        self.inner.id()
    }

    fn current_commit(&self) -> CommitCounter {
        self.inner.current_commit()
    }

    fn src(&self) -> Rectangle<f64, Buffer> {
        self.inner.src()
    }

    fn transform(&self) -> Transform {
        self.inner.transform()
    }

    fn geometry(&self, scale: Scale<f64>) -> Rectangle<i32, Physical> {
        self.inner.geometry(scale)
    }

    fn damage_since(&self, scale: Scale<f64>, commit: Option<CommitCounter>) -> DamageSet<i32, Physical> {
        self.inner.damage_since(scale, commit)
    }

    fn opaque_regions(&self, scale: Scale<f64>) -> OpaqueRegions<i32, Physical> {
        // Relative to the element; the corners show what is under them.
        let at = self.inner.geometry(scale).loc;
        let picture = Rectangle::new(self.picture.loc - at, self.picture.size);
        let clear: Vec<_> = self
            .inner
            .opaque_regions(scale)
            .into_iter()
            .filter_map(|r| clear_of_corners(r, picture, self.radius))
            .collect();
        OpaqueRegions::from_slice(&clear)
    }

    fn alpha(&self) -> f32 {
        self.inner.alpha()
    }

    fn kind(&self) -> Kind {
        self.inner.kind()
    }
}

impl RenderElement<GlesRenderer> for RoundedSurface {
    fn draw(
        &self,
        frame: &mut GlesFrame<'_, '_>,
        src: Rectangle<f64, Buffer>,
        dst: Rectangle<i32, Physical>,
        damage: &[Rectangle<i32, Physical>],
        opaque_regions: &[Rectangle<i32, Physical>],
        cache: Option<&UserDataMap>,
    ) -> Result<(), GlesError> {
        let m = Map::new(self.source, src, dst, self.picture);
        frame.override_default_tex_program(
            self.program.clone(),
            vec![
                Uniform::new("map", (m.x.0 as f32, m.x.1 as f32, m.y.0 as f32, m.y.1 as f32)),
                Uniform::new("origin", (m.origin.0 as f32, m.origin.1 as f32)),
                Uniform::new("size", (self.picture.size.w as f32, self.picture.size.h as f32)),
                Uniform::new("radius", self.radius as f32),
            ],
        );
        let drawn =
            RenderElement::<GlesRenderer>::draw(&self.inner, frame, src, dst, damage, opaque_regions, cache);
        frame.clear_tex_program_override();
        drawn
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rect<K>(x: i32, y: i32, w: i32, h: i32) -> Rectangle<i32, K> {
        Rectangle::new((x, y).into(), (w, h).into())
    }

    fn put(m: &Map, (u, v): (f64, f64)) -> (f64, f64) {
        (m.x.0 * u + m.y.0 * v + m.origin.0, m.x.1 * u + m.y.1 * v + m.origin.1)
    }

    fn near(a: (f64, f64), b: (f64, f64)) {
        assert!((a.0 - b.0).abs() < 1e-6 && (a.1 - b.1).abs() < 1e-6, "{a:?} {b:?}");
    }

    #[test]
    fn a_whole_buffer_fills_its_picture() {
        let source = Source { size: (1345, 1892).into(), transform: Transform::Normal, y_inverted: false };
        let src = Rectangle::from_size((1345.0, 1892.0).into());
        let at = rect(100, 200, 700, 900);
        let m = Map::new(source, src, at, at);
        near(put(&m, (0.0, 0.0)), (0.0, 0.0));
        near(put(&m, (1.0, 1.0)), (700.0, 900.0));
        // Upside down in memory: the renderer's coordinates run from -1.
        let m = Map::new(Source { y_inverted: true, ..source }, src, at, at);
        near(put(&m, (0.0, -1.0)), (0.0, 900.0));
    }

    #[test]
    fn a_cut_subsurface_is_measured_in_the_picture() {
        // The buffer's right half, drawn 50, 60 into the picture.
        let source = Source { size: (200, 100).into(), transform: Transform::Normal, y_inverted: false };
        let src = Rectangle::new((100.0, 0.0).into(), (100.0, 100.0).into());
        let m = Map::new(source, src, rect(150, 160, 300, 300), rect(100, 100, 700, 900));
        near(put(&m, (0.5, 0.0)), (50.0, 60.0));
        near(put(&m, (1.0, 1.0)), (350.0, 360.0));
    }

    #[test]
    fn it_undoes_the_renderers_own_mapping_for_every_transform() {
        use Transform::*;
        let (w, h) = (300.0, 200.0);
        let at = rect(0, 0, w as i32, h as i32);
        for transform in [Normal, _90, _180, _270, Flipped, Flipped90, Flipped180, Flipped270] {
            let size = transform.transform_size(Size::<i32, Buffer>::from((w as i32, h as i32)));
            let src = Rectangle::from_size(size.to_f64());
            let m = Map::new(Source { size, transform, y_inverted: false }, src, at, at);
            // As the renderer finds a pixel's place in the buffer: its
            // transform's matrix, moved back to where the buffer begins.
            let t = transform.matrix();
            let turn = |x: f64, y: f64| {
                (t[0][0] as f64 * x + t[1][0] as f64 * y, t[0][1] as f64 * x + t[1][1] as f64 * y)
            };
            let far = turn(w, h);
            for (x, y) in [(0.0, 0.0), (w, 0.0), (0.0, h), (70.0, 30.0)] {
                let (u, v) = turn(x, y);
                let uv = ((u - far.0.min(0.0)) / size.w as f64, (v - far.1.min(0.0)) / size.h as f64);
                near(put(&m, uv), (x, y));
            }
        }
    }

    #[test]
    fn the_corner_rows_are_not_opaque() {
        let picture = rect(10, 10, 200, 100);
        assert_eq!(clear_of_corners(picture, picture, 19.5), Some(rect(10, 30, 200, 60)));
        assert_eq!(clear_of_corners(rect(50, 0, 20, 40), picture, 20.0), Some(rect(50, 30, 20, 10)));
        assert_eq!(clear_of_corners(picture, picture, 60.0), None);
    }
}
