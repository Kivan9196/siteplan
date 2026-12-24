# frozen_string_literal: true
require 'sketchup.rb'
require 'json'
require_relative 'fast_view'
require_relative 'glb_buildings'
require_relative 'grading'
require_relative 'confidence'

module SitePlanLiveMap
  # SketchUp 2022 has the model builders, but not the live imagery overlay.
  class Satellite < (defined?(Sketchup::Overlay) ? Sketchup::Overlay : Object)
    def initialize(model, pixels)
      super('siteplan.jijeokdo.vworld', '브이월드 항공영상')
      @model = model
      @batches = []
      split = model.get_attribute('siteplan','splitGround')
      model.entities.grep(Sketchup::Group).each do |root|
        next unless %w[01_현황지형 01_도로 01_블록 01_녹지].include?(root.name)
        parts = split ? root.entities.grep(Sketchup::Group) : [root]
        parts.each do |part|
          points,uvs = [],[]
          tr = split ? part.transformation : IDENTITY
          part.entities.grep(Sketchup::Face).each do |face|
            next if split && !face.get_attribute('siteplan','tin')
            helper = face.get_UVHelper(true,false)
            face.outer_loop.vertices.each do |vertex|
              p = vertex.position.transform(tr)
              uv = helper.get_front_UVQ(vertex.position)
              points << Geom::Point3d.new(p.x,p.y,p.z + 0.04.m)
              uvs << [uv.x.to_f / uv.z.to_f,1.0 - uv.y.to_f / uv.z.to_f,1.0]
            end
          end
          @batches << [root,part,points,uvs] unless points.empty?
        end
      end
      @uvs = @batches.flat_map(&:last)
      width,height = pixels.unpack('V2')
      raise '영상 크기 오류' unless [width,height].all? { |n| (1..4096).cover?(n) } && pixels.bytesize == 8+width*height*8
      @images = [0,1].map do |i|
        size = width*height*4
        image = Sketchup::ImageRep.new
        image.set_data(width,height,32,0,pixels.byteslice(8+i*size,size))
        image
      end
      @image = @images.first
      @count = 0
    end

    attr_reader :count, :uvs

    def select_map(index)
      loaded = !!@texture
      stop if loaded
      @image = @images.fetch(index)
      start if loaded
      @model.active_view.invalidate
    end

    def start
      @texture = @model.active_view.load_texture(@image)
    end

    def stop
      @model.active_view.release_texture(@texture) if @texture
      @texture = nil
    end

    def draw(view)
      return unless @texture
      view.drawing_color = 'white'
      @batches.each do |root,part,points,uvs|
        next unless root.valid? && root.visible? && root.layer.visible?
        next unless part.valid? && part.visible? && part.layer.visible?
        view.draw(GL_TRIANGLES,points,texture: @texture,uvs: uvs)
      end
      view.draw_text([18,18],'공간정보 오픈플랫폼 브이월드 · 국토교통부 | 지형 ' + @model.get_attribute('siteplan','terrain'),
                     color: 'black',size: 11)
      @count += 1
    end
  end

  def self.attach
    folder = ENV.fetch('SITEPLAN_SITE_RUN')
    model = Sketchup.active_model
    expected = ENV.fetch('SITEPLAN_VIEW_MODEL',File.join(folder,'대지모델.skp'))
    return if !model || model.path.empty? || !File.exist?(expected) || !File.identical?(model.path,expected)

    menu = UI.menu('Plugins').add_submenu('지적도 및 대지 생성  |  도시 조감')
    begin
      SitePlanFastView.attach(model,enabled: ENV['SITEPLAN_FAST_VIEW'] != '0',menu: menu)
    rescue StandardError => e
      File.write(File.join(folder,'fast_view_error.txt'),[e.message,*e.backtrace].join("\n"))
    end
    SitePlanGlbBuildings.install_menu(model,menu)
    return if ENV['SITEPLAN_VIEW_ONLY'] == '1'

    SitePlanGrade.menu(model,folder)
    SitePlanConfidence.install(model,menu)
    menu.add_item('도시 조감 ↔ 경계선 검토') do
      next unless model.valid? && Sketchup.active_model == model
      opts = model.rendering_options
      detail = opts['EdgeDisplayMode'] == 0
      opts['EdgeDisplayMode'] = detail ? 1 : 0
      %w[02_지적경계 03_도로경계 09_하천망 10_공원녹지계획 11_계획도로 13_제방필지].each do |name|
        layer = model.layers[name]
        layer.visible = detail if layer
      end
      model.active_view.invalidate
    end
    # Only the legacy ground map can be replaced by a live satellite overlay.
    return if %w[geometry projection].include?(model.get_attribute('siteplan','sceneMode'))
    return unless ENV['SITEPLAN_PLAIN'] == '0'
    unless defined?(Sketchup::Overlay) && model.respond_to?(:overlays)
      UI.messagebox('실시간 항공영상은 SketchUp 2023 이상에서 지원합니다. 기본 지도를 표시합니다.')
      return
    end
    python = ENV.fetch('SITEPLAN_SITE_PYTHON')
    pixels = IO.popen([python,'-B',File.join(__dir__,'imagery.py')],'rb', &:read)
    raise '브이월드 영상 로드 실패' unless pixels.bytesize > 8
    overlay = Satellite.new(model,pixels)
    model.overlays.add(overlay)
    overlay.enabled = true
    ['녹지·학교 항공영상','전체 항공영상','기본 지표 지도'].each_with_index do |label,idx|
      menu.add_item(label) do
        next unless model.valid? && Sketchup.active_model == model
        overlay.select_map(idx) if idx < 2
        overlay.enabled = idx < 2
        model.active_view.invalidate
      end
    end
    UI.menu('Plugins').add_item('지적도 및 대지 생성  |  브이월드 항공영상 켜기·끄기') do
      next unless model.valid? && Sketchup.active_model == model
      overlay.enabled = !overlay.enabled?
      model.active_view.invalidate
    end
    model.active_view.refresh
    UI.start_timer(3,false) do
      status = {enabled: overlay.enabled?, draws: overlay.count, bytes: pixels.bytesize,
                triangles: overlay.uvs.size / 3, uv: overlay.uvs.first(3)}
      File.write(File.join(folder,'live.json'),JSON.generate(status))
    end
  rescue StandardError => e
    File.write(File.join(folder,'live_error.txt'),[e.message,*e.backtrace].join("\n"))
    UI.messagebox('항공영상 연결을 확인하세요. 기본 지도를 표시합니다.')
  end
  UI.start_timer(2,false) { attach }
end
