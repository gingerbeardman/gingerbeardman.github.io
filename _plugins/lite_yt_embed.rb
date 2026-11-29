module Jekyll
  class YouTubeEmbed < Liquid::Tag
    def initialize(tag_name, input, tokens)
      super
      @input = input.strip
    end

    def render(context)
      parts = @input.split(' ')
      
      # Initialize default values
      id = parts[0]
      aspect_ratio = '16/9'
      start_time = '0'
      width = nil
      
      # Process remaining arguments
      parts[1..-1].each do |part|
        if part.start_with?('@')
          # This is a timestamp
          start_time = part.gsub('@', '')
        elsif part.match?(/\A\d+%\z/)
          # This is a width, e.g. 50% (centred)
          width = part
        elsif part.match?(%r{\d+/\d+})
          # This is an aspect ratio
          aspect_ratio = part
        end
      end

      style = "aspect-ratio: #{aspect_ratio};"
      style += " width: #{width}; margin-left: auto; margin-right: auto;" if width

      <<~HTML
        <lite-youtube 
          style="#{style}" 
          videoid="#{id}" 
          params="start=#{start_time}&modestbranding=2">
        </lite-youtube>
      HTML
    end
  end
end

Liquid::Template.register_tag('youtube', Jekyll::YouTubeEmbed)